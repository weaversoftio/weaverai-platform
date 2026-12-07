"""Gitea PR/issue tools for reviewing and collaborating on agent-built app repos.

Ported from sdlc-agent's tools/gitea.py, which is internal-only (drives that
service's own embedded webhook/PR-review loop against a static GITEA_PAT) --
this gives an external agent connected to dev-mcp the same review surface, so
it isn't limited to push-only. Scoped to the fixed `apps` org like every other
dev-mcp tool (see gitea_repo.py): takes a bare `project` name rather than
sdlc-agent's "owner/repo" string, and reuses gitea_repo's per-session PAT
(ctx.get_state("gitea_pat"), minted by server.py's GiteaSessionAuthMiddleware)
instead of a static token.
"""

from fastmcp import Context

from ..server import mcp
from . import gitea_repo


def _repo(project: str) -> str:
    return f"{gitea_repo.ORG}/{project}"


@mcp.tool
async def gitea_pr_diff(project: str, pr_id: int, ctx: Context) -> str:
    """Fetch the unified diff of a pull request on an agent-built app repo."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/pulls/{pr_id}.diff")
        r.raise_for_status()
        return r.text


@mcp.tool
async def gitea_list_changed_files(project: str, pr_id: int, ctx: Context) -> list[dict]:
    """List files changed in a pull request with status (added/modified/deleted) and additions/deletions."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/pulls/{pr_id}/files")
        r.raise_for_status()
        return [
            {
                "filename": f["filename"],
                "status": f["status"],
                "additions": f.get("additions", 0),
                "deletions": f.get("deletions", 0),
            }
            for f in r.json()
        ]


@mcp.tool
async def gitea_get_file(project: str, path: str, ref: str, ctx: Context) -> str:
    """Read the raw contents of a file at a specific commit/branch in the project's repo."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/raw/{path}", params={"ref": ref})
        r.raise_for_status()
        return r.text


@mcp.tool
async def gitea_post_comment(project: str, issue_or_pr_id: int, body: str, ctx: Context) -> dict:
    """Post a markdown comment on an issue or pull request."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.post(f"/repos/{_repo(project)}/issues/{issue_or_pr_id}/comments", json={"body": body})
        r.raise_for_status()
        return {"id": r.json().get("id"), "url": r.json().get("html_url")}


@mcp.tool
async def gitea_set_labels(project: str, issue_id: int, labels: list[str], ctx: Context) -> dict:
    """Replace the labels on an issue or PR. Labels must already exist in the repo."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.put(f"/repos/{_repo(project)}/issues/{issue_id}/labels", json={"labels": labels})
        r.raise_for_status()
        return {"applied": labels}


@mcp.tool
async def gitea_open_issue(project: str, title: str, body: str, labels: list[str], ctx: Context) -> dict:
    """Open a new issue on the project's repo."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.post(
            f"/repos/{_repo(project)}/issues",
            json={"title": title, "body": body, "labels": labels},
        )
        r.raise_for_status()
        return {"number": r.json().get("number"), "url": r.json().get("html_url")}


@mcp.tool
async def gitea_issue_list(project: str, ctx: Context, state: str = "open") -> list[dict]:
    """List issues on the project's repo (not PRs — use gitea_pr_list for
    those; Gitea's /issues endpoint returns both unless filtered).

    Args:
        state: "open" | "closed" | "all"
    """
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/issues", params={"state": state, "type": "issues"})
        r.raise_for_status()
        return [
            {"number": i["number"], "title": i["title"], "state": i["state"], "url": i.get("html_url")}
            for i in r.json()
        ]


@mcp.tool
async def gitea_issue_close(project: str, issue_id: int, ctx: Context) -> dict:
    """Close an issue (or a pull request — Gitea treats PRs as issues for
    this endpoint too)."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.patch(f"/repos/{_repo(project)}/issues/{issue_id}", json={"state": "closed"})
        r.raise_for_status()
        return {"number": issue_id, "state": "closed"}


@mcp.tool
async def gitea_branches_list(project: str, ctx: Context) -> list[dict]:
    """List branches on the project's repo: [{name, sha, protected}, ...]."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/branches")
        r.raise_for_status()
        return [
            {"name": b["name"], "sha": b.get("commit", {}).get("id"), "protected": b.get("protected", False)}
            for b in r.json()
        ]


@mcp.tool
async def gitea_pr_create(project: str, title: str, head: str, base: str, body: str, ctx: Context) -> dict:
    """Open a pull request from `head` branch into `base` (usually "main").

    `head` must already exist on the remote first — push it with
    commit_and_push(project, message, branch=head), typically after
    git_checkout(project, head, create=True).
    """
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.post(
            f"/repos/{_repo(project)}/pulls",
            json={"title": title, "head": head, "base": base, "body": body},
        )
        r.raise_for_status()
        pr = r.json()
        return {"number": pr.get("number"), "url": pr.get("html_url")}


@mcp.tool
async def gitea_pr_list(project: str, ctx: Context, state: str = "open") -> list[dict]:
    """List pull requests. state: "open" | "closed" | "all"."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/pulls", params={"state": state})
        r.raise_for_status()
        return [
            {
                "number": pr["number"],
                "title": pr["title"],
                "head": pr["head"]["ref"],
                "base": pr["base"]["ref"],
                "state": pr["state"],
                "url": pr.get("html_url"),
            }
            for pr in r.json()
        ]


@mcp.tool
async def gitea_pr_view(project: str, pr_id: int, ctx: Context) -> dict:
    """Get a single PR's state, mergeability, and head/base refs — check
    `mergeable` before calling gitea_pr_merge."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.get(f"/repos/{_repo(project)}/pulls/{pr_id}")
        r.raise_for_status()
        pr = r.json()
        return {
            "number": pr["number"],
            "title": pr["title"],
            "state": pr["state"],
            "merged": pr.get("merged", False),
            "mergeable": pr.get("mergeable"),
            "head": pr["head"]["ref"],
            "base": pr["base"]["ref"],
            "url": pr.get("html_url"),
        }


@mcp.tool
async def gitea_pr_merge(project: str, pr_id: int, ctx: Context, merge_method: str = "merge") -> dict:
    """Merge a pull request.

    Args:
        merge_method: "merge" | "rebase" | "rebase-merge" | "squash"

    ASSUMPTION (unverified against a live Gitea instance — flag if this
    422s): Gitea's merge endpoint takes the merge style in a JSON field
    literally named "Do" (capitalized — that's the wire name in Gitea's own
    API schema, unlike every other field here). Response body on success is
    not relied on here (some Gitea versions return it empty), so the return
    value is synthesized from the request instead of r.json().
    """
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        r = await c.post(f"/repos/{_repo(project)}/pulls/{pr_id}/merge", json={"Do": merge_method})
        r.raise_for_status()
        return {"number": pr_id, "merged": True, "method": merge_method}
