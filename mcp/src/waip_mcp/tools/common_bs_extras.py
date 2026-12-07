"""Common-BS and gateway extras not covered by the generic components.py.

Anything not added here can be regenerated via scripts/sync_from_openapi.py.
"""

from ..client import endpoint, request
from ..server import mcp


@endpoint("GET", "/api/common-bs/components/with-httproute")
@mcp.tool
async def common_bs_with_httproute() -> list[dict]:
    """Installed common-bs components that have an HTTPRoute (sidebar list)."""
    return await request("GET", "/api/common-bs/components/with-httproute")


@endpoint("PATCH", "/api/common-bs/components/{name}/main-ui-route")
@mcp.tool
async def common_bs_main_ui_route(name: str, ui_httproute_name: str) -> dict:
    """Switch which HTTPRoute is the main UI for a common-bs component."""
    return await request(
        "PATCH",
        f"/api/common-bs/components/{name}/main-ui-route",
        json={"ui_httproute_name": ui_httproute_name},
    )


@endpoint("POST", "/api/common-bs/components/auto-install-all")
@mcp.tool
async def common_bs_auto_install_all() -> dict:
    """Queue auto-install for all uninstalled common-bs components (admin)."""
    return await request("POST", "/api/common-bs/components/auto-install-all")


@endpoint("GET", "/api/common-bs/components/{name}/services")
@mcp.tool
async def common_bs_services(name: str) -> dict:
    """List Kubernetes Services from a common-bs component's Helm release."""
    return await request("GET", f"/api/common-bs/components/{name}/services")


@endpoint("GET", "/api/gateway/components/{name}/services")
@mcp.tool
async def gateway_services(name: str) -> dict:
    """List Kubernetes Services from a gateway component's Helm release."""
    return await request("GET", f"/api/gateway/components/{name}/services")
