"""Session-safe workspace tools — one checkout dir + one lock per project name,
NOT a single global. sdlc-agent's tools/coding.py uses a single unlocked
process-global `_active` dict (set via set_workspace()/workspace()), which is
only safe because its one consumer (workflows/chat.py) never touches it — it
shells out to the `claude` CLI with cwd=workdir instead. That pattern doesn't
exist here: dev-mcp exposes list_files/read_file/write_file/edit_file/run_bash
as independent MCP tool calls that can arrive interleaved from a remote
multi-call session, so a single global dir would let one project's tool call
silently clobber another's in-flight state. Every tool here takes an explicit
`project` argument and resolves its own checkout + lock from a registry keyed
by that name.
"""

import asyncio
import base64
import io
import os
import re
import tarfile
from pathlib import Path

from fastmcp import Context

from ..server import mcp
from . import vcs

WORKSPACE_ROOT = Path(os.environ.get("WORKSPACE_ROOT", "/workspace"))
WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

GITEA_ORG = os.environ.get("GITEA_ORG", "apps")

# Same kebab-case convention as backend app_catalog.validate_name/mcp_catalog.NAME_RE —
# project is a repo/catalog name, not a free-form path, and must never reach a path
# join unsanitized (it would otherwise let "project" escape WORKSPACE_ROOT the same
# way an unvalidated "path" would).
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
    """Lazy clone-if-missing. Persists on local disk for the pod's lifetime —
    no session/TTL cleanup in v1 (single admin-driven usage, known limitation).

    `token` (this session's Gitea PAT) is only actually used on the clone path —
    once cached in _dirs, later calls never touch Gitea again."""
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
    """Local `git init` for a brand-new, still-empty Gitea repo (project_create
    calls this before the first commit — there's nothing to clone yet since the
    repo has no branches until that first push lands)."""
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
async def export_archive(project: str, ctx: Context) -> dict:
    """Tar+gzip a project's whole workspace (excluding .git) and return it
    base64-encoded in one call.

    Materializing a full checkout onto a *local* machine otherwise means one
    read_file round-trip per file, or shelling out via run_bash — the latter
    exposes whatever git plumbing lives in the workspace (see clone_into's
    origin-scrubbing note in vcs.py) for no reason, since the caller isn't
    a Gitea session and has no business touching that credential. This is
    the single-call alternative for that "get it onto my machine" case.

    Whole tree is buffered in memory and base64 inflates the payload ~33%,
    so this suits small-to-medium repos, not multi-GB ones.
    """
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for p in sorted(base.rglob("*")):
                rel = p.relative_to(base)
                if any(part == ".git" for part in rel.parts):
                    continue
                if p.is_file():
                    tar.add(p, arcname=str(rel))
        data = buf.getvalue()
        return {
            "project": project,
            "filename": f"{project}.tar.gz",
            "content_b64": base64.b64encode(data).decode("ascii"),
            "size_bytes": len(data),
        }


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
async def run_bash(project: str, command: str, timeout_s: int = 60, *, ctx: Context) -> dict:
    """Run a shell command in a project's workspace dir. Returns {exit, stdout, stderr}."""
    async with _lock(project):
        base = await _ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(base),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {"exit": -1, "stdout": "", "stderr": f"<timeout after {timeout_s}s>"}
        return {
            "exit": proc.returncode,
            "stdout": stdout.decode("utf-8", "replace")[-4000:],
            "stderr": stderr.decode("utf-8", "replace")[-2000:],
        }


@mcp.tool
async def commit_and_push(project: str, message: str, branch: str = "main", *, ctx: Context) -> dict:
    """Stage all changes in a project's workspace, commit, and push (triggers CI)."""
    async with _lock(project):
        token = await ctx.get_state("gitea_pat")
        base = await _ensure_checked_out(project, token)
        return await vcs.commit_and_push(str(base), f"{GITEA_ORG}/{project}", message, token, branch)
