"""Git operations — clone, commit, push, status/diff/log/pull for AppPilot.

Same conventions as dev-mcp's vcs: pure functions, explicit workdir/repo
params, no hidden global state, PAT scrubbed from returned errors, argv-list
subprocess (no shell interpolation, no injection surface).
"""

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse, urlunparse

log = logging.getLogger("apppilot.tools.vcs")

GITEA_URL = os.environ.get("GITEA_URL", "http://gitea-http.platform.svc:3000").rstrip("/")
GIT_AUTHOR_NAME = os.environ.get("GIT_AUTHOR_NAME", "apppilot")
GIT_AUTHOR_EMAIL = os.environ.get("GIT_AUTHOR_EMAIL", "apppilot@weaverai.local")

_subprocess_runner = asyncio.create_subprocess_exec


def _authed_url(repo: str, token: str) -> str:
    """Build https://oauth2:<pat>@host/.../<repo>.git for clone/push."""
    parsed = urlparse(GITEA_URL)
    netloc = parsed.netloc
    if token:
        netloc = f"oauth2:{token}@{netloc}"
    return urlunparse((parsed.scheme, netloc, f"/{repo}.git", "", "", ""))


async def _run(argv: list[str], cwd: str | None = None) -> tuple[int, str, str]:
    proc = await _subprocess_runner(
        *argv,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def clone_into(repo: str, target_dir: Path, token: str, branch: str = "main") -> Path:
    """Clone repo into target_dir (creating parents). Unlike sdlc-agent's clone()
    (which always allocates a fresh tempdir per call), dev-mcp needs a stable,
    reusable checkout path per project — see tools/workspace.py's registry."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    url = _authed_url(repo, token)
    rc, _out, err = await _run(["git", "clone", "--depth=1", "-b", branch, url, str(target_dir)])
    if rc != 0:
        shutil.rmtree(target_dir, ignore_errors=True)
        msg = err.replace(token, "***") if token else err
        raise RuntimeError(f"git clone failed: {msg}")
    # `url` above has the session PAT baked in, and git just persisted it verbatim
    # as origin's URL in .git/config — readable indefinitely via `git remote -v`,
    # `cat .git/config`, or even read_file(project, ".git/config") (only list_files
    # filters out .git, not read_file). fetch/pull/push all build their own authed
    # URL per call (see pull()/commit_and_push() below) and never read origin, so
    # nothing needs the credential to be stored. Strip it immediately.
    await _run(["git", "remote", "set-url", "origin", _authed_url(repo, "")], cwd=str(target_dir))
    return target_dir


async def checkout_new_branch(cwd: str, branch: str) -> dict:
    """Create and switch to a new local branch off the current HEAD — for
    starting feature work that hasn't been pushed anywhere yet, so there's no
    remote branch to fetch. Push it into existence with commit_and_push(...,
    branch=branch)."""
    rc, _out, err = await _run(["git", "checkout", "-b", branch], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git checkout -b failed: {err}")
    return {"branch": branch, "created": True}


async def checkout_remote_branch(cwd: str, repo: str, token: str, branch: str) -> dict:
    """Fetch `branch` from Gitea (shallow) and check it out, creating/resetting
    a same-named local branch to match — for resuming work on a branch that
    already exists remotely (e.g. adding a commit to an already-open PR).
    Mirrors pull()'s fetch-by-explicit-URL + hard-reset shallow approach, just
    checking out a branch instead of resetting the current one."""
    url = _authed_url(repo, token)
    rc, _out, err = await _run(["git", "fetch", "--depth=1", url, branch], cwd=cwd)
    if rc != 0:
        msg = err.replace(token, "***") if token else err
        raise RuntimeError(f"git fetch failed: {msg}")
    rc, _out, err = await _run(["git", "checkout", "-B", branch, "FETCH_HEAD"], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git checkout failed: {err}")
    return {"branch": branch, "created": False}


async def init_local(target_dir: Path) -> Path:
    """`git init` an empty local dir — for a brand-new Gitea repo with no
    branches yet (nothing to clone until the first push lands)."""
    # Match Gitea/AppPilot's default branch. `git init` otherwise uses
    # `master` on older git, and later `push HEAD:main` diverges.
    rc, _out, err = await _run(["git", "init", "-b", "main"], cwd=str(target_dir))
    if rc != 0:
        rc, _out, err = await _run(["git", "init"], cwd=str(target_dir))
        if rc != 0:
            raise RuntimeError(f"git init failed: {err}")
        await _run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=str(target_dir))
    return target_dir


async def clone(repo: str, branch: str = "main") -> Path:
    """Clone a repo to a fresh temp dir."""
    workdir = Path(tempfile.mkdtemp(prefix="apppilot-"))
    return await clone_into(repo, workdir, token="", branch=branch)


async def status(cwd: str) -> str:
    """`git status --porcelain=v1 -b` — machine-readable status with a leading branch line."""
    rc, out, err = await _run(["git", "status", "--porcelain=v1", "-b"], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git status failed: {err}")
    return out


async def diff(cwd: str, path: str | None = None, staged: bool = False) -> str:
    """Unified diff of working-tree (or staged) changes, optionally scoped to one path."""
    argv = ["git", "diff"]
    if staged:
        argv.append("--staged")
    if path:
        argv += ["--", path]
    rc, out, err = await _run(argv, cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git diff failed: {err}")
    return out


async def log(cwd: str, limit: int = 20) -> list[dict]:
    """Recent commits as [{sha, author, date, message}, ...], newest first.

    \\x1f (unit separator) delimits fields instead of a printable character —
    commit subjects routinely contain ":", "|", "-", so anything printable
    risks misparsing a real commit message as a field boundary.
    """
    rc, out, err = await _run(
        ["git", "log", f"-{limit}", "--date=iso-strict", "--format=%H\x1f%an\x1f%ad\x1f%s"],
        cwd=cwd,
    )
    if rc != 0:
        raise RuntimeError(f"git log failed: {err}")
    commits = []
    for line in out.splitlines():
        if not line.strip():
            continue
        sha, author, date, message = line.split("\x1f", 3)
        commits.append({"sha": sha, "author": author, "date": date, "message": message})
    return commits


async def head_info(cwd: str) -> dict:
    """Current branch name and HEAD sha for a checkout.

    `sha` is None on an unborn branch — a fresh `init_local` with no commits
    yet (project_create's path before the first push lands) — where the
    branch name still resolves via HEAD's symbolic ref but there's no commit
    for `rev-parse HEAD` to return.
    """
    rc, branch_out, err = await _run(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git symbolic-ref failed: {err}")
    rc, sha_out, _err = await _run(["git", "rev-parse", "HEAD"], cwd=cwd)
    return {"branch": branch_out.strip(), "sha": sha_out.strip() if rc == 0 else None}


async def pull(cwd: str, repo: str, token: str, branch: str = "main") -> dict:
    """Fetch `branch` from a freshly-authed URL and hard-reset the checkout to it.

    Fetches by explicit URL rather than the `origin` remote recorded at clone
    time — that remote's embedded PAT is whatever session did the original
    clone, which may be long gone. Uses fetch + hard-reset (not a merge pull):
    workspaces are shallow (--depth=1) clones with no shared history to merge
    against, the same reason clone_into/commit_and_push avoid merges too.
    This discards any uncommitted local changes in the workspace.
    """
    url = _authed_url(repo, token)
    rc, _out, err = await _run(["git", "fetch", "--depth=1", url, branch], cwd=cwd)
    if rc != 0:
        msg = err.replace(token, "***") if token else err
        raise RuntimeError(f"git fetch failed: {msg}")
    rc, _out, err = await _run(["git", "reset", "--hard", "FETCH_HEAD"], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git reset failed: {err}")
    info = await head_info(cwd)
    return {"ok": True, "sha": info["sha"]}


async def commit_and_push(workspace_dir: str, repo: str, message: str, token: str, branch: str = "main") -> dict:
    """Stage all changes, commit with the given message, push to the named branch.

    Args:
        workspace_dir: absolute path to the cloned workspace
        repo: "<owner>/<name>", e.g. "apps/todo-app"
        message: commit message
        token: this session's Gitea PAT (see server.py's GiteaSessionAuthMiddleware)
        branch: branch to push to
    """
    cwd = workspace_dir
    await _run(["git", "config", "user.name", GIT_AUTHOR_NAME], cwd=cwd)
    await _run(["git", "config", "user.email", GIT_AUTHOR_EMAIL], cwd=cwd)

    rc, _, err = await _run(["git", "add", "-A"], cwd=cwd)
    if rc != 0:
        return {"ok": False, "step": "add", "error": err}

    rc, out, _ = await _run(["git", "status", "--porcelain"], cwd=cwd)
    if not out.strip():
        return {"ok": True, "no_changes": True, "message": "no files changed"}

    rc, _, err = await _run(["git", "commit", "-m", message], cwd=cwd)
    if rc != 0:
        return {"ok": False, "step": "commit", "error": err}

    pushed = await _push_rebased(cwd, repo, token, branch)
    if not pushed["ok"]:
        return pushed

    rc, sha, _ = await _run(["git", "rev-parse", "HEAD"], cwd=cwd)
    sha = sha.strip()
    return {
        "ok": True,
        "sha": sha,
        "commit_url": f"{GITEA_URL}/{repo}/commit/{sha}",
    }


async def empty_commit_and_push(
    workspace_dir: str, repo: str, message: str, token: str, branch: str = "main"
) -> dict:
    """Create an empty commit and push — used by app_build to re-trigger CI."""
    cwd = workspace_dir
    await _run(["git", "config", "user.name", GIT_AUTHOR_NAME], cwd=cwd)
    await _run(["git", "config", "user.email", GIT_AUTHOR_EMAIL], cwd=cwd)

    rc, _, err = await _run(["git", "commit", "--allow-empty", "-m", message], cwd=cwd)
    if rc != 0:
        return {"ok": False, "step": "commit", "error": err}

    pushed = await _push_rebased(cwd, repo, token, branch)
    if not pushed["ok"]:
        return pushed

    rc, sha, _ = await _run(["git", "rev-parse", "HEAD"], cwd=cwd)
    sha = sha.strip()
    return {
        "ok": True,
        "sha": sha,
        "commit_url": f"{GITEA_URL}/{repo}/commit/{sha}",
        "empty": True,
    }


async def _push_rebased(cwd: str, repo: str, token: str, branch: str) -> dict:
    """Fetch remote `branch`, rebase the new commit on top, then push.

    Workspaces are long-lived in the AppPilot pod. A second Open WebUI session
    (or an operator commit like a CI workflow fix) can move `main` while this
    checkout is still at the previous HEAD — a raw `git push HEAD:main` then
    fails with "fetch first". Rebase keeps local edits and the remote history.
    """
    url = _authed_url(repo, token)
    rc, _, err = await _run(["git", "fetch", "--depth=50", url, branch], cwd=cwd)
    if rc != 0:
        low = (err or "").lower()
        missing_remote = (
            "couldn't find remote ref" in low
            or "unable to find remote ref" in low
            or "does not match any" in low
        )
        if not missing_remote:
            msg = err.replace(token, "***") if token else err
            return {"ok": False, "step": "fetch", "error": msg}
    else:
        rc_rb, _, err_rb = await _run(["git", "rebase", "FETCH_HEAD"], cwd=cwd)
        if rc_rb != 0:
            await _run(["git", "rebase", "--abort"], cwd=cwd)
            rc_m, _, err_m = await _run(
                ["git", "merge", "--no-edit", "-X", "ours", "FETCH_HEAD"], cwd=cwd
            )
            if rc_m != 0:
                msg = (err_rb or err_m).replace(token, "***") if token else (err_rb or err_m)
                return {"ok": False, "step": "rebase", "error": msg}

    rc, _, err = await _run(["git", "push", url, f"HEAD:{branch}"], cwd=cwd)
    if rc != 0:
        msg = err.replace(token, "***") if token else err
        return {"ok": False, "step": "push", "error": msg}
    return {"ok": True}
