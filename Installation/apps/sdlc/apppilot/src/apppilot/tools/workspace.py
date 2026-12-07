"""Session-safe workspace tools — one checkout dir + one lock per project name.

Narrower than dev-mcp: list/read/write/edit/commit_and_push only.
No run_bash, no export_archive — AppPilot updates are edit + commit_and_push.
"""

import asyncio
import os
import re
from pathlib import Path

from fastmcp import Context

from ..server import mcp
from . import vcs

WORKSPACE_ROOT = Path(os.environ.get("WORKSPACE_ROOT", "/workspace"))
WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

GITEA_ORG = os.environ.get("GITEA_ORG", "apps")

# Same kebab-case convention as backend app_catalog.validate_name/mcp_catalog.NAME_RE.
PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")

_dirs: dict[str, Path] = {}
_locks: dict[str, asyncio.Lock] = {}


def _validate_project(project: str) -> None:
    if not project or not PROJECT_RE.match(project):
        raise ValueError(f"invalid project name: {project!r}; must match {PROJECT_RE.pattern}")


def _lock(project: str) -> asyncio.Lock:
    if project not in _locks:
        _locks[project] = asyncio.Lock()
    return _locks[project]


async def _ensure_checked_out(project: str, token: str) -> Path:
    """Lazy clone-if-missing. Persists on local disk for the pod's lifetime."""
    _validate_project(project)
    d = _dirs.get(project)
    if d and d.is_dir():
        return d
    d = WORKSPACE_ROOT / project
    if not d.exists():
        await vcs.clone_into(f"{GITEA_ORG}/{project}", d, token)
    _dirs[project] = d
    return d


async def _ensure_checked_out_empty(project: str) -> Path:
    """Local `git init` for a brand-new, still-empty Gitea repo."""
    _validate_project(project)
    d = WORKSPACE_ROOT / project
    d.mkdir(parents=True, exist_ok=True)
    await vcs.init_local(d)
    _dirs[project] = d
    return d


def _safe_path(base: Path, rel: str) -> Path:
    """Resolve rel inside base, refuse traversal."""
    base_r = base.resolve()
    full = (base_r / rel).resolve()
    if base_r != full and base_r not in full.parents:
        raise ValueError(f"path escapes workspace: {rel}")
    return full


@mcp.tool
async def list_files(project: str, *, ctx: Context, pattern: str = "**/*") -> list[str]:
    """List files in a project's workspace matching a glob pattern.

    Args:
        project: repo name under the apps org, e.g. "todo-app"
        pattern: glob, e.g. "**/*.py" or "src/**" (default lists everything, excluding .git)
    """
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        out = []
        for p in base.glob(pattern):
            rel = p.relative_to(base)
            if any(part == ".git" for part in rel.parts):
                continue
            if p.is_file():
                out.append(str(rel))
        return sorted(out)


@mcp.tool
async def read_file(project: str, path: str, ctx: Context) -> str:
    """Read a file from a project's workspace (UTF-8, errors=replace)."""
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        p = _safe_path(base, path)
        if not p.is_file():
            return f"<not a file: {path}>"
        return p.read_text(encoding="utf-8", errors="replace")


@mcp.tool
async def write_file(project: str, path: str, content: str, ctx: Context) -> str:
    """Create or overwrite a file in a project's workspace (parent dirs created as needed)."""
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        p = _safe_path(base, path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} bytes to {path}"


@mcp.tool
async def edit_file(project: str, path: str, find: str, replace: str, ctx: Context) -> str:
    """Replace the first occurrence of `find` with `replace` in a file."""
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        p = _safe_path(base, path)
        if not p.is_file():
            return f"<not a file: {path}>"
        text = p.read_text(encoding="utf-8")
        if find not in text:
            return f"<no match for find string in {path}>"
        p.write_text(text.replace(find, replace, 1), encoding="utf-8")
        return f"replaced 1 occurrence in {path}"


@mcp.tool
async def commit_and_push(project: str, message: str, branch: str = "main", *, ctx: Context) -> dict:
    """Stage all changes in a project's workspace, commit, and push (triggers CI).

    This is the AppPilot update path: edit files via write_file/edit_file, then
    commit_and_push. There is no separate app_update tool.
    """
    async with _lock(project):
        token = await ctx.get_state("gitea_pat")
        base = await _ensure_checked_out(project, token)
        return await vcs.commit_and_push(str(base), f"{GITEA_ORG}/{project}", message, token, branch)
