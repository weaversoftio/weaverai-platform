from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..client import request
from ..server import mcp

Catalog = Literal["components", "databases", "gateway", "common-bs"]

_CATALOG_PATHS: dict[str, str] = {
    "components": "/api/components",
    "databases": "/api/databases",
    "gateway": "/api/gateway/components",
    "common-bs": "/api/common-bs/components",
}


def _base(catalog: str) -> str:
    if catalog not in _CATALOG_PATHS:
        raise ToolError(f"Unknown catalog '{catalog}'. Use one of: {list(_CATALOG_PATHS)}")
    return _CATALOG_PATHS[catalog]


# ---------- discovery ----------

@mcp.tool
async def components_list(catalog: Catalog = "components") -> list[dict]:
    """List all components in a catalog (available + installed)."""
    return await request("GET", f"{_base(catalog)}/")


@mcp.tool
async def components_installed(catalog: Catalog = "components") -> list[dict]:
    """List only installed components."""
    return await request("GET", f"{_base(catalog)}/installed")


@mcp.tool
async def components_with_ui(catalog: Catalog = "components") -> list[dict]:
    """List installed components that expose a UI (has_ui: true)."""
    return await request("GET", f"{_base(catalog)}/with-ui")


@mcp.tool
async def components_status(name: str, catalog: Catalog = "components") -> dict:
    """Status snapshot: state (available/installing/installed/failed), pipeline metadata."""
    return await request("GET", f"{_base(catalog)}/{name}/status")


@mcp.tool
async def components_variables(name: str, catalog: Catalog = "components") -> dict:
    """Pipeline variable schema: name, type, default, required, sensitive."""
    return await request("GET", f"{_base(catalog)}/{name}/variables")


@mcp.tool
async def components_catalog_httproutes(name: str, catalog: Catalog = "components") -> dict:
    """List HTTPRoute YAMLs declared in this component's catalog dir."""
    return await request("GET", f"{_base(catalog)}/{name}/catalog-httproutes")


# ---------- lifecycle ----------

@mcp.tool
async def components_install(
    name: str,
    catalog: Catalog = "components",
    variables: Annotated[dict | None, Field(description="Pipeline variable values keyed by name")] = None,
    values: Annotated[dict | None, Field(description="Helm values overrides")] = None,
    reinstall_upgrade: Annotated[bool, Field(description="If True, helm upgrade --install in place; if False, normal install (errors if already installed)")] = False,
    main_ui_route: Annotated[str | None, Field(description="HTTPRoute filename to use as the UI route")] = None,
) -> dict:
    """Queue helm install (async). Returns installation_id; poll with installations_status / installations_wait."""
    body: dict = {}
    if variables is not None:
        body["variables"] = variables
    if values is not None:
        body["values"] = values
    if reinstall_upgrade:
        body["reinstall_upgrade"] = True
    if main_ui_route:
        body["main_ui_route"] = main_ui_route
    return await request("POST", f"{_base(catalog)}/{name}/install", json=body)


@mcp.tool
async def components_uninstall(
    name: str,
    catalog: Catalog = "components",
    variables: dict | None = None,
) -> dict:
    """Run uninstall pipeline. Synchronous on the server side."""
    body = {"variables": variables} if variables is not None else {}
    return await request("POST", f"{_base(catalog)}/{name}/uninstall", json=body)


@mcp.tool
async def components_clear_state(name: str, catalog: Catalog = "components") -> dict:
    """Reset a stuck 'installing'/'failed' state in the platform DB without touching k8s."""
    return await request("POST", f"{_base(catalog)}/{name}/clear-installation-state")


@mcp.tool
async def components_claim(
    name: str,
    catalog: Catalog = "components",
    namespace: str = "platform",
    helm_release_names: Annotated[list[str] | None, Field(description="Helm release names to verify exist in `namespace`. None = auto-detect from pipeline.yaml `*_RELEASE` / `RELEASE_NAME` defaults.")] = None,
    main_ui_route: Annotated[str | None, Field(description="HTTPRoute filename to use as the UI route. None = auto-detect single catalog route.")] = None,
) -> dict:
    """Mark an existing helm release as installed without running the install pipeline.

    Verifies every named release exists in `namespace` (reads helm-storage secrets),
    then writes the same DB fields a successful install would. Re-claim is a no-op for
    components already in completed state. 404 if any release is missing."""
    body: dict = {"namespace": namespace}
    if helm_release_names is not None:
        body["helm_release_names"] = helm_release_names
    if main_ui_route is not None:
        body["main_ui_route"] = main_ui_route
    return await request("POST", f"{_base(catalog)}/{name}/claim", json=body)


@mcp.tool
async def components_restart(name: str, catalog: Catalog = "components") -> dict:
    """Rolling-restart the component's deployment(s)."""
    return await request("POST", f"{_base(catalog)}/{name}/restart")


@mcp.tool
async def components_ensure_httproute(name: str, catalog: Catalog = "components") -> dict:
    """Create/ensure the HTTPRoute exists. Returns {url, hostname}."""
    return await request("POST", f"{_base(catalog)}/{name}/ensure-httproute")


# ---------- runtime introspection ----------

@mcp.tool
async def components_deployment(name: str, namespace: str | None = None, catalog: Catalog = "components") -> dict:
    """Kubernetes deployment status: replicas, conditions, pods."""
    return await request("GET", f"{_base(catalog)}/{name}/deployment", params={"namespace": namespace} if namespace else None)


@mcp.tool
async def components_installation_logs(name: str, catalog: Catalog = "components") -> dict:
    """Last accumulated install/uninstall logs from the platform DB."""
    return await request("GET", f"{_base(catalog)}/{name}/installation-logs")


@mcp.tool
async def components_pod_logs(
    name: str,
    pod: str,
    tail_lines: int = 200,
    namespace: str | None = None,
    catalog: Catalog = "components",
) -> dict:
    """Tail last N lines of a pod's logs via kubectl."""
    params: dict = {"tail_lines": tail_lines}
    if namespace:
        params["namespace"] = namespace
    return await request("GET", f"{_base(catalog)}/{name}/pods/{pod}/logs", params=params)


@mcp.tool
async def components_pod_describe(name: str, pod: str, namespace: str | None = None, catalog: Catalog = "components") -> dict:
    """`kubectl describe pod` output."""
    params = {"namespace": namespace} if namespace else None
    return await request("GET", f"{_base(catalog)}/{name}/pods/{pod}/describe", params=params)


@mcp.tool
async def components_pod_kill(name: str, pod: str, namespace: str | None = None, catalog: Catalog = "components") -> dict:
    """Force-delete a pod. The deployment will recreate it."""
    params = {"namespace": namespace} if namespace else None
    return await request("DELETE", f"{_base(catalog)}/{name}/pods/{pod}", params=params)


@mcp.tool
async def components_url(name: str, catalog: Catalog = "components") -> dict:
    """Resolved external URL for the component's UI (via Gateway HTTPRoute)."""
    return await request("GET", f"{_base(catalog)}/{name}/url")


# ---------- values.yaml in-place edit ----------

@mcp.tool
async def components_values_put(
    name: str,
    values_yaml: Annotated[str, Field(description="Full raw values.yaml content (text). Replaces the current file.")],
    catalog: Catalog = "components",
) -> dict:
    """Overwrite the catalog values.yaml. Server may auto-trigger helm upgrade if the change requires it."""
    return await request("PUT", f"{_base(catalog)}/{name}/values", json={"values_yaml": values_yaml})
