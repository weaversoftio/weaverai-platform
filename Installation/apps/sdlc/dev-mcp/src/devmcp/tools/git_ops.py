"""First-class git tools for a project's workspace — status/diff/log/pull/clone,
exposed directly as MCP tools rather than only reachable through commit_and_push
or by shelling out via run_bash. Same per-project lock + lazy-checkout pattern as
workspace.py's tools (reused from there, not duplicated), same per-session Gitea
PAT threaded through ctx.get_state("gitea_pat").
"""

import shutil

from fastmcp import Context

from ..server import mcp
from . import vcs, workspace


@mcp.tool
async def git_status(project: str, ctx: Context) -> str:
    """Working-tree status (porcelain) and current branch for a project's workspace."""
    async with workspace._lock(project):
        base = await workspace._ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        return await vcs.status(str(base))


@mcp.tool
async def git_diff(project: str, ctx: Context, path: str = "", staged: bool = False) -> str:
    """Unified diff of uncommitted changes in a project's workspace.

    Args:
        path: restrict the diff to one file/dir (default: whole tree)
        staged: diff staged (index) changes instead of the working tree
    """
    async with workspace._lock(project):
        base = await workspace._ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        return await vcs.diff(str(base), path=path or None, staged=staged)


@mcp.tool
async def git_log(project: str, ctx: Context, limit: int = 20) -> list[dict]:
    """Recent commit history for a project's workspace: [{sha, author, date, message}, ...]."""
    async with workspace._lock(project):
        base = await workspace._ensure_checked_out(project, await ctx.get_state("gitea_pat"))
        return await vcs.log(str(base), limit=limit)


@mcp.tool
async def git_pull(project: str, ctx: Context, branch: str = "main") -> dict:
    """Fetch `branch` from Gitea and hard-reset the workspace to it.

    Discards any uncommitted local changes — commit_and_push first if there's
    in-progress work worth keeping.
    """
    async with workspace._lock(project):
        token = await ctx.get_state("gitea_pat")
        base = await workspace._ensure_checked_out(project, token)
        return await vcs.pull(str(base), f"{workspace.GITEA_ORG}/{project}", token, branch)


@mcp.tool
async def git_checkout(project: str, branch: str, ctx: Context, create: bool = False) -> dict:
    """Switch a project's workspace to `branch`.

    create=True: make a brand-new local branch off the current HEAD, for
    starting feature work that hasn't been pushed anywhere yet.
    create=False (default): fetch `branch` from Gitea and check it out,
    resetting any same-named local branch to match it — for resuming work on
    a branch that already exists remotely (e.g. adding a commit to an open PR).

    Follow with commit_and_push(project, message, branch=branch) to push
    commits back to it, and gitea_pr_create to open a PR once it's pushed.
    """
    async with workspace._lock(project):
        token = await ctx.get_state("gitea_pat")
        base = await workspace._ensure_checked_out(project, token)
        if create:
            return await vcs.checkout_new_branch(str(base), branch)
        return await vcs.checkout_remote_branch(str(base), f"{workspace.GITEA_ORG}/{project}", token, branch)


@mcp.tool
async def git_clone(project: str, ctx: Context, branch: str = "main", force: bool = False) -> dict:
    """Clone (or re-clone) a project's workspace at the given branch.

    A no-op that just reports the current branch/sha if the workspace already
    exists and `force` is false. `force=True` discards the existing checkout and
    clones fresh — the only way to switch branches, since workspaces are shallow
    (--depth=1) clones with no other-branch history to check out locally.
    """
    async with workspace._lock(project):
        workspace._validate_project(project)
        token = await ctx.get_state("gitea_pat")
        base = workspace.WORKSPACE_ROOT / project
        if force and base.exists():
            shutil.rmtree(base, ignore_errors=True)
            workspace._dirs.pop(project, None)
        if not base.exists():
            await vcs.clone_into(f"{workspace.GITEA_ORG}/{project}", base, token, branch)
            workspace._dirs[project] = base
        else:
            base = await workspace._ensure_checked_out(project, token)
        info = await vcs.head_info(str(base))
        return {"project": project, "path": str(base), **info}
