from ..client import request
from ..server import mcp


@mcp.tool
async def hf_ensure_pvc(namespace: str | None = None) -> dict:
    """Ensure namespace + model PVC exist (admin)."""
    body = {"namespace": namespace} if namespace else {}
    return await request("POST", "/api/huggingface/ensure-pvc", json=body)


@mcp.tool
async def hf_download(
    repo_id: str,
    revision: str | None = None,
    namespace: str | None = None,
    hf_token: str | None = None,
    storage_size: str | None = None,
    storage_class_name: str | None = None,
) -> dict:
    """Start a K8s Job that clones an HF repo into the model PVC (admin)."""
    body: dict = {"repo_id": repo_id}
    if revision is not None:
        body["revision"] = revision
    if namespace is not None:
        body["namespace"] = namespace
    if hf_token is not None:
        body["hf_token"] = hf_token
    if storage_size is not None:
        body["storage_size"] = storage_size
    if storage_class_name is not None:
        body["storage_class_name"] = storage_class_name
    return await request("POST", "/api/huggingface/download", json=body)


@mcp.tool
async def hf_jobs_list(namespace: str | None = None) -> dict:
    """List HF download jobs."""
    return await request("GET", "/api/huggingface/jobs", params={"namespace": namespace} if namespace else None)


@mcp.tool
async def hf_job_logs(job_name: str) -> dict:
    """Logs from an HF download job's pod."""
    return await request("GET", f"/api/huggingface/jobs/{job_name}/logs")


@mcp.tool
async def hf_job_stop(job_name: str) -> dict:
    """Kill an HF download job's pod (admin)."""
    return await request("POST", f"/api/huggingface/jobs/{job_name}/stop")


@mcp.tool
async def hf_job_delete(job_name: str) -> dict:
    """Delete an HF job (admin)."""
    return await request("DELETE", f"/api/huggingface/jobs/{job_name}")


@mcp.tool
async def hf_pvc_delete(pvc_name: str) -> dict:
    """Delete a model PVC, freeing storage (admin)."""
    return await request("DELETE", f"/api/huggingface/pvcs/{pvc_name}")


@mcp.tool
async def hf_models_list() -> dict:
    """Models present on the model PVC."""
    return await request("GET", "/api/huggingface/models")
