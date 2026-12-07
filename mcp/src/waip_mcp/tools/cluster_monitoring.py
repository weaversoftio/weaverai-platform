from ..client import request
from ..server import mcp


@mcp.tool
async def cluster_monitoring_status() -> dict:
    """Install status of metrics-server and kube-prometheus-stack."""
    return await request("GET", "/api/cluster-monitoring/status")


@mcp.tool
async def cluster_monitoring_node_usage() -> dict:
    """Per-node CPU/memory/disk/network usage, sourced from Prometheus."""
    return await request("GET", "/api/cluster-monitoring/nodes")


@mcp.tool
async def cluster_monitoring_pod_usage(namespace: str | None = None) -> dict:
    """Per-pod CPU/memory usage, sourced from Prometheus. Optionally filter by namespace."""
    return await request(
        "GET", "/api/cluster-monitoring/pods", params={"namespace": namespace} if namespace else None
    )
