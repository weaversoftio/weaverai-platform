from ..client import request
from ..server import mcp


@mcp.tool
async def inference_list() -> list[dict]:
    """All vLLM model deployments."""
    return await request("GET", "/api/inference/")


@mcp.tool
async def inference_deploy(
    model_name: str,
    repo_id: str,
    replicas: int = 1,
    resources: dict | None = None,
    extra: dict | None = None,
) -> dict:
    """Queue a vLLM deployment for an HF model (admin)."""
    body: dict = {"model_name": model_name, "repo_id": repo_id, "replicas": replicas}
    if resources is not None:
        body["resources"] = resources
    if extra:
        body.update(extra)
    return await request("POST", "/api/inference/deploy", json=body)


@mcp.tool
async def inference_get(name: str) -> dict:
    """Get a single deployment record."""
    return await request("GET", f"/api/inference/{name}")


@mcp.tool
async def inference_status(name: str) -> dict:
    """Live K8s status for a deployment."""
    return await request("GET", f"/api/inference/{name}/status")


@mcp.tool
async def inference_update(name: str, replicas: int | None = None, resources: dict | None = None) -> dict:
    """Update replicas and/or resources (admin)."""
    body: dict = {}
    if replicas is not None:
        body["replicas"] = replicas
    if resources is not None:
        body["resources"] = resources
    return await request("PUT", f"/api/inference/{name}", json=body)


@mcp.tool
async def inference_delete(name: str) -> dict:
    """Delete a deployment (admin)."""
    return await request("DELETE", f"/api/inference/{name}")


@mcp.tool
async def inference_restart(name: str) -> dict:
    """Rolling restart (admin)."""
    return await request("POST", f"/api/inference/{name}/restart")


@mcp.tool
async def inference_stop(name: str) -> dict:
    """Scale to 0 replicas (admin)."""
    return await request("POST", f"/api/inference/{name}/stop")


@mcp.tool
async def inference_logs(name: str) -> dict:
    """Pod logs for a deployment."""
    return await request("GET", f"/api/inference/{name}/logs")


@mcp.tool
async def inference_httproute(name: str, hostname: str | None = None) -> dict:
    """Create/update HTTPRoute for a deployment (admin)."""
    body = {"hostname": hostname} if hostname else {}
    return await request("POST", f"/api/inference/{name}/httproute", json=body)


@mcp.tool
async def inference_add_to_gateway(name: str) -> dict:
    """Register the deployment behind the gateway (admin)."""
    return await request("POST", f"/api/inference/{name}/add-to-gateway")


@mcp.tool
async def inference_model_source_nodes() -> dict:
    """Available nodes for PVC host-path placement."""
    return await request("GET", "/api/inference/model-sources/nodes")
