from ..client import request
from ..server import mcp


@mcp.tool
async def n8n_instances_list() -> dict:
    """List configured n8n instances (never returns API keys, only has_api_key)."""
    return await request("GET", "/api/n8n/instances")


@mcp.tool
async def n8n_instance_upsert(
    name: str = "n8n",
    base_url: str | None = None,
    namespace: str | None = None,
    api_key: str | None = None,
) -> dict:
    """Create/update an n8n instance's settings (base_url override, namespace, API key)."""
    body = {"name": name, "base_url": base_url, "namespace": namespace, "api_key": api_key}
    return await request("POST", "/api/n8n/instances", json=body)


@mcp.tool
async def n8n_workflows_list(
    instance_id: int, active: bool | None = None, tags: str | None = None
) -> dict:
    """List all workflows on an n8n instance (fully paginated, never truncated)."""
    params: dict = {}
    if active is not None:
        params["active"] = active
    if tags:
        params["tags"] = tags
    return await request(
        "GET", f"/api/n8n/instances/{instance_id}/workflows", params=params or None
    )


@mcp.tool
async def n8n_workflow_get(instance_id: int, workflow_id: str) -> dict:
    """Get a single n8n workflow's full definition."""
    return await request("GET", f"/api/n8n/instances/{instance_id}/workflows/{workflow_id}")


@mcp.tool
async def n8n_workflow_create(instance_id: int, workflow: dict) -> dict:
    """Create a new n8n workflow from a workflow definition object."""
    return await request("POST", f"/api/n8n/instances/{instance_id}/workflows", json=workflow)


@mcp.tool
async def n8n_workflow_update(instance_id: int, workflow_id: str, workflow: dict) -> dict:
    """Replace an existing n8n workflow's definition."""
    return await request(
        "PUT", f"/api/n8n/instances/{instance_id}/workflows/{workflow_id}", json=workflow
    )


@mcp.tool
async def n8n_workflow_delete(instance_id: int, workflow_id: str) -> dict:
    """Delete an n8n workflow."""
    return await request("DELETE", f"/api/n8n/instances/{instance_id}/workflows/{workflow_id}")


@mcp.tool
async def n8n_workflow_activate(instance_id: int, workflow_id: str) -> dict:
    """Activate an n8n workflow."""
    return await request(
        "POST", f"/api/n8n/instances/{instance_id}/workflows/{workflow_id}/activate"
    )


@mcp.tool
async def n8n_workflow_deactivate(instance_id: int, workflow_id: str) -> dict:
    """Deactivate an n8n workflow."""
    return await request(
        "POST", f"/api/n8n/instances/{instance_id}/workflows/{workflow_id}/deactivate"
    )


@mcp.tool
async def n8n_executions_list(instance_id: int, workflow_id: str | None = None) -> dict:
    """List workflow executions on an n8n instance (fully paginated, never truncated)."""
    return await request(
        "GET",
        f"/api/n8n/instances/{instance_id}/executions",
        params={"workflow_id": workflow_id} if workflow_id else None,
    )


@mcp.tool
async def n8n_execution_get(instance_id: int, execution_id: str) -> dict:
    """Get a single n8n workflow execution's detail/result."""
    return await request("GET", f"/api/n8n/instances/{instance_id}/executions/{execution_id}")


@mcp.tool
async def n8n_execution_delete(instance_id: int, execution_id: str) -> dict:
    """Delete an n8n workflow execution record."""
    return await request("DELETE", f"/api/n8n/instances/{instance_id}/executions/{execution_id}")
