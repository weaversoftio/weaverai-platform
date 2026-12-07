from ..client import login as _login, logout as _logout, request
from ..server import mcp


@mcp.tool
async def auth_login(username: str, password: str) -> dict:
    """Log into WAIP. Stores tokens in-process. Returns role and user (token NOT echoed)."""
    return await _login(username, password)


@mcp.tool
async def auth_logout() -> dict:
    """Clear in-process tokens and best-effort revoke on the server."""
    return await _logout()


@mcp.tool
async def auth_me() -> dict:
    """Current user + role from the platform."""
    return await request("GET", "/api/auth/me")
