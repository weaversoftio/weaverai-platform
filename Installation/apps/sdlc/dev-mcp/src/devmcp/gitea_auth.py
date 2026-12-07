"""Per-session Gitea PAT minting.

Each MCP session gets its own Gitea token, minted from GITEA_ADMIN_USER's
account via Gitea's own admin API (basic auth), instead of a single PAT
manually created once and baked into the pod's env at deploy time. Callers
never see admin credentials — only the minted token, threaded explicitly
through tool calls (see server.py's GiteaSessionAuthMiddleware).
"""

import os

import httpx

GITEA_URL = os.environ.get("GITEA_URL", "http://gitea-http.platform.svc:3000").rstrip("/")
GITEA_ADMIN_USER = os.environ.get("GITEA_ADMIN_USER", "")
GITEA_ADMIN_PASSWORD = os.environ.get("GITEA_ADMIN_PASSWORD", "")

# Same scopes main.py's now-removed bootstrap used to mint with.
SCOPES = ["write:repository", "write:issue", "write:user", "write:organization"]


async def mint_session_token(session_id: str) -> str:
    """Mint a fresh Gitea PAT for GITEA_ADMIN_USER, named for this MCP session.

    Raises RuntimeError before making any network call if admin creds aren't
    configured, and lets httpx's own error propagate on a Gitea-side failure.
    """
    if not (GITEA_ADMIN_USER and GITEA_ADMIN_PASSWORD):
        raise RuntimeError("GITEA_ADMIN_USER/GITEA_ADMIN_PASSWORD not configured")

    async with httpx.AsyncClient(base_url=f"{GITEA_URL}/api/v1", timeout=30.0) as c:
        r = await c.post(
            f"/users/{GITEA_ADMIN_USER}/tokens",
            auth=(GITEA_ADMIN_USER, GITEA_ADMIN_PASSWORD),
            json={"name": f"dev-mcp-session-{session_id}", "scopes": SCOPES},
        )
        r.raise_for_status()
        return r.json()["sha1"]
