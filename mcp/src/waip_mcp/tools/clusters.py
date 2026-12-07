import os
from pathlib import Path

from ..client import _client, _auth_headers, endpoint, request
from ..server import mcp


@mcp.tool
async def clusters_list() -> list[dict]:
    """All registered clusters (admin)."""
    return await request("GET", "/api/clusters/")


@mcp.tool
async def clusters_current() -> dict:
    """The currently-connected cluster (or 404 mapped to error)."""
    return await request("GET", "/api/clusters/current")


@mcp.tool
async def clusters_overview_fast() -> dict:
    """Cluster snapshot without slow infra/operator probes (metrics, resources, components)."""
    return await request("GET", "/api/clusters/current/overview/fast")


@mcp.tool
async def clusters_overview_slow() -> dict:
    """Slow part of the cluster overview (infrastructure_components, operators)."""
    return await request("GET", "/api/clusters/current/overview/slow")


@mcp.tool
async def clusters_overview() -> dict:
    """Comprehensive snapshot (cluster_info, metrics, resources, components, infra, operators)."""
    return await request("GET", "/api/clusters/current/overview")


@mcp.tool
async def clusters_test(api_url: str, token: str) -> dict:
    """Test connectivity to a cluster API URL with a token. Does not save."""
    return await request("POST", "/api/clusters/test", json={"api_url": api_url, "token": token})


@mcp.tool
async def clusters_create(name: str, api_url: str, token: str) -> dict:
    """Register a new cluster (admin)."""
    return await request("POST", "/api/clusters/", json={"name": name, "api_url": api_url, "token": token})


@mcp.tool
async def clusters_connect(cluster_id: int) -> dict:
    """Set this cluster as active. Disconnects any other (admin)."""
    return await request("PUT", f"/api/clusters/{cluster_id}/connect")


@mcp.tool
async def clusters_delete(cluster_id: int) -> dict:
    """Delete cluster + cascade components (admin)."""
    return await request("DELETE", f"/api/clusters/{cluster_id}")


@mcp.tool
async def clusters_infrastructure_list() -> dict:
    """All infrastructure components and their installed status."""
    return await request("GET", "/api/clusters/infrastructure/components")


@mcp.tool
async def clusters_infrastructure_install(component_names: list[str], variables: dict | None = None) -> dict:
    """Bulk install infra components (admin)."""
    body: dict = {"component_names": component_names}
    if variables is not None:
        body["variables"] = variables
    return await request("POST", "/api/clusters/infrastructure/components/install", json=body)


@mcp.tool
async def clusters_infrastructure_pod_logs(component: str, pod: str, tail_lines: int = 200) -> dict:
    """Tail logs of a specific infra-component pod."""
    return await request("GET", f"/api/clusters/infrastructure/{component}/pods/{pod}/logs", params={"tail_lines": tail_lines})


@mcp.tool
async def clusters_gateway_info() -> dict:
    """Gateway host/port currently configured."""
    return await request("GET", "/api/clusters/gateway/info")


@mcp.tool
async def clusters_headlamp_url() -> dict:
    """Resolved Headlamp UI URL (hostname + protocol)."""
    return await request("GET", "/api/clusters/headlamp/url")


@mcp.tool
async def clusters_headlamp_set_hostname(hostname: str) -> dict:
    """Update Headlamp HTTPRoute hostname (admin)."""
    return await request("PUT", "/api/clusters/headlamp/hostname", json={"hostname": hostname})


@mcp.tool
async def clusters_mark_wizard_completed() -> dict:
    """Set wizard_completed=true on the current cluster (admin)."""
    return await request("POST", "/api/clusters/mark-wizard-completed")


@endpoint("GET", "/api/clusters/{cluster_id}/kubeconfig")
@mcp.tool
async def clusters_kubeconfig(cluster_id: int, save_to_path: str | None = None) -> dict:
    """Export a kubeconfig YAML for a cluster (admin).

    If `save_to_path` is given, writes the YAML there with mode 0600 and
    returns the path. Otherwise returns the YAML text in `kubeconfig`.
    """
    headers = _auth_headers()
    async with _client() as c:
        r = await c.get(f"/api/clusters/{int(cluster_id)}/kubeconfig", headers=headers)
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}", "body": r.text[:400]}
    yaml = r.text
    if save_to_path:
        p = Path(save_to_path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(yaml)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return {"path": str(p), "size_bytes": p.stat().st_size}
    return {"kubeconfig": yaml}
