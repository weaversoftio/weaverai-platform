from ..client import request
from ..server import mcp


@mcp.tool
async def registry_creds_list() -> list[dict]:
    """List stored registry credentials (passwords are not returned)."""
    return await request("GET", "/api/registry-credentials/")


@mcp.tool
async def registry_creds_create(name: str, registry_host: str, username: str, password: str, tls_verify: bool = True) -> dict:
    """Create a credential and sync as ImagePullSecret to all namespaces (admin)."""
    return await request(
        "POST",
        "/api/registry-credentials/",
        json={"name": name, "registry_host": registry_host, "username": username, "password": password, "tls_verify": tls_verify},
    )


@mcp.tool
async def registry_creds_delete(credential_id: int) -> dict:
    """Delete a credential (admin)."""
    return await request("DELETE", f"/api/registry-credentials/{credential_id}")


@mcp.tool
async def registry_creds_sync(credential_id: int, namespaces: list[str]) -> dict:
    """Sync a credential to specific namespaces as ImagePullSecret (admin)."""
    return await request("POST", f"/api/registry-credentials/{credential_id}/sync", json={"namespaces": namespaces})
