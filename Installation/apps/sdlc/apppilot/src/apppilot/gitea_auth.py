"""Per-session Gitea PAT minting for AppPilot.

Each MCP session gets its own Gitea token, minted from GITEA_USER's account
via Gitea's API (basic auth). Callers never see the password — only the
minted token, threaded through tool calls (see server.py's
GiteaSessionAuthMiddleware).

Scoped to repository + organization write. Gitea's
``POST /orgs/{org}/repos`` requires ``write:organization`` in addition to
``write:repository`` (confirmed against this cluster: 403 without it).
Still no issue/PR/user scopes — those stay on ``dev-mcp``.
"""

import os

import httpx

GITEA_URL = os.environ.get("GITEA_URL", "http://gitea-http.platform.svc:3000").rstrip("/")
GITEA_USER = os.environ.get("GITEA_USER", "")
GITEA_PASSWORD = os.environ.get("GITEA_PASSWORD", "")

SCOPES = ["write:repository", "write:organization"]


async def mint_session_token(session_id: str) -> str:
    """Mint a fresh Gitea PAT for GITEA_USER, named for this MCP session.

    Raises RuntimeError before making any network call if creds aren't
    configured, and lets httpx's own error propagate on a Gitea-side failure.
    """
    if not (GITEA_USER and GITEA_PASSWORD):
        raise RuntimeError("GITEA_USER/GITEA_PASSWORD not configured")

    async with httpx.AsyncClient(base_url=f"{GITEA_URL}/api/v1", timeout=30.0) as c:
        r = await c.post(
            f"/users/{GITEA_USER}/tokens",
            auth=(GITEA_USER, GITEA_PASSWORD),
            json={"name": f"apppilot-session-{session_id}", "scopes": SCOPES},
        )
        r.raise_for_status()
        return r.json()["sha1"]
