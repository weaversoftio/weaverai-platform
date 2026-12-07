"""WAIP MCP Store tools."""
from typing import Any, Optional

from ..client import request
from ..server import mcp


@mcp.tool
async def mcp_store_list() -> list[dict[str, Any]]:
    """List MCP Store catalog entries (one row per entry, latest version)."""
    return await request("GET", "/api/mcp")


@mcp.tool
async def mcp_store_get(name: str) -> dict[str, Any]:
    """Get full detail (versions, manifest, install status, tools) for one MCP entry."""
    return await request("GET", f"/api/mcp/{name}")


@mcp.tool
async def mcp_store_installed() -> list[dict[str, Any]]:
    """List installed MCPs with proxy URLs + tool schemas — ready to wire into an MCP client."""
    return await request("GET", "/api/mcp/installed")


@mcp.tool
async def mcp_store_install(name: str) -> dict[str, Any]:
    """Install (or upgrade to latest) an MCP entry. Cluster-wide singleton."""
    return await request("POST", f"/api/mcp/{name}/install", json={})


@mcp.tool
async def mcp_store_uninstall(name: str) -> dict[str, Any]:
    """Uninstall an MCP entry."""
    return await request("POST", f"/api/mcp/{name}/uninstall", json={})


@mcp.tool
async def mcp_store_publish(
    name: str,
    version: str,
    kind: str,
    transport: str,
    image: str,
    command: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    public: bool = False,
) -> dict[str, Any]:
    """Publish an image-only MCP (kind=http|stdio)."""
    manifest: dict[str, Any] = {
        "kind": kind,
        "transport": transport,
        "image": image,
        "tags": tags or [],
        "public": public,
        "tools_introspect": True,
    }
    if command:
        manifest["command"] = command
    return await request("POST", "/api/mcp/publish", json={
        "name": name,
        "version": version,
        "manifest": manifest,
    })


@mcp.tool
async def mcp_store_publish_external(
    name: str,
    version: str,
    upstream_url: str,
    upstream_secret_ref: Optional[str] = None,
    transport: str = "sse",
    tags: Optional[list[str]] = None,
    public: bool = False,
) -> dict[str, Any]:
    """Publish a third-party MCP by URL. Platform proxies through it."""
    body: dict[str, Any] = {
        "name": name,
        "version": version,
        "upstream_url": upstream_url,
        "manifest": {
            "transport": transport,
            "tags": tags or [],
            "public": public,
            "tools_introspect": True,
        },
    }
    if upstream_secret_ref is not None:
        body["upstream_secret_ref"] = upstream_secret_ref
    return await request("POST", "/api/mcp/publish-external", json=body)


@mcp.tool
async def mcp_store_refresh_tools(name: str) -> dict[str, Any]:
    """Force re-fetch of the MCP's tools/list."""
    return await request("POST", f"/api/mcp/{name}/refresh-tools", json={})


@mcp.tool
async def mcp_store_tools(name: str) -> list[dict[str, Any]]:
    """Get cached tool schema for an installed MCP."""
    return await request("GET", f"/api/mcp/{name}/tools")


@mcp.tool
async def mcp_store_audit(name: str, limit: int = 100) -> list[dict[str, Any]]:
    """Get the recent proxy-call audit log for an installed MCP entry."""
    return await request("GET", f"/api/mcp/{name}/audit", params={"limit": limit})


@mcp.tool
async def mcp_store_versions(name: str) -> list[dict[str, Any]]:
    """List all published versions of an MCP entry, newest first."""
    return await request("GET", f"/api/mcp/{name}/versions")


@mcp.tool
async def mcp_store_delete_version(name: str, version: str) -> dict[str, Any]:
    """Delete a specific published version of an MCP entry.

    Fails with 409 if the version is currently installed.
    """
    return await request("DELETE", f"/api/mcp/{name}/{version}")


@mcp.tool
async def mcp_store_registry_search(
    q: Optional[str] = None, cursor: Optional[str] = None
) -> dict[str, Any]:
    """Search the official public MCP Registry for servers to import into the store."""
    params: dict[str, Any] = {}
    if q:
        params["q"] = q
    if cursor:
        params["cursor"] = cursor
    return await request("GET", "/api/mcp/registry/search", params=params)


@mcp.tool
async def mcp_store_registry_get(server_name: str, version: Optional[str] = None) -> dict[str, Any]:
    """Get one public registry server's detail, including install-eligible options."""
    params = {"version": version} if version else None
    return await request("GET", f"/api/mcp/registry/servers/{server_name}", params=params)


@mcp.tool
async def mcp_store_registry_import(
    server_name: str,
    option_index: int,
    version: Optional[str] = None,
    name: Optional[str] = None,
    auto_install: bool = False,
) -> dict[str, Any]:
    """Import a public registry server into the store (publishes it locally).

    `option_index` selects which of the server's remotes/packages to use — get it
    from `mcp_store_registry_search`/`mcp_store_registry_get`'s `options` list.
    Set `auto_install` to publish and immediately start installing it.
    """
    body: dict[str, Any] = {
        "server_name": server_name,
        "option_index": option_index,
        "auto_install": auto_install,
    }
    if version is not None:
        body["version"] = version
    if name is not None:
        body["name"] = name
    return await request("POST", "/api/mcp/registry/import", json=body)
