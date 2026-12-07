"""Service token (wpat_) management. Admin-only on the backend.

Use these to mint long-lived API tokens for agents/automation. Set the
returned plaintext token as `WAIP_TOKEN` env in the MCP environment.
"""

from ..client import request, endpoint
from ..server import mcp


@endpoint("POST", "/api/auth/tokens")
@mcp.tool
async def service_token_create(
    name: str,
    role: str = "admin",
    expires_in_days: int | None = None,
) -> dict:
    """Mint a new service token. Plaintext token is returned ONCE -- store it.

    role: 'admin' or 'viewer'. expires_in_days: optional TTL.
    Returns: {id, name, role, token, expires_at}.
    """
    body = {"name": name, "role": role}
    if expires_in_days is not None:
        body["expires_in_days"] = int(expires_in_days)
    return await request("POST", "/api/auth/tokens", json=body)


@endpoint("GET", "/api/auth/tokens")
@mcp.tool
async def service_tokens_list() -> list[dict]:
    """List all service tokens (no plaintext)."""
    return await request("GET", "/api/auth/tokens")


@endpoint("DELETE", "/api/auth/tokens/{token_id}")
@mcp.tool
async def service_token_revoke(token_id: int) -> dict:
    """Revoke a service token by id."""
    return await request("DELETE", f"/api/auth/tokens/{int(token_id)}")
