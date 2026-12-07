from ..client import request
from ..server import mcp


@mcp.tool
async def gpu_operator_status() -> dict:
    """Helm chart install status from K8s."""
    return await request("GET", "/api/gpu-operator/status")


@mcp.tool
async def gpu_operator_resources() -> dict:
    """Allocatable GPU inventory per node."""
    return await request("GET", "/api/gpu-operator/resources")


@mcp.tool
async def gpu_operator_mig_capabilities() -> dict:
    """Detected MIG profile support per node."""
    return await request("GET", "/api/gpu-operator/mig/capabilities")


@mcp.tool
async def gpu_operator_install(variables: dict | None = None) -> dict:
    """Helm install the GPU operator (admin)."""
    body = {"variables": variables} if variables is not None else {}
    return await request("POST", "/api/gpu-operator/install", json=body)


@mcp.tool
async def gpu_operator_uninstall() -> dict:
    """Helm uninstall (admin)."""
    return await request("POST", "/api/gpu-operator/uninstall")


@mcp.tool
async def gpu_operator_config_get() -> dict:
    """Current MIG/operator config."""
    return await request("GET", "/api/gpu-operator/config")


@mcp.tool
async def gpu_operator_config_put(
    mig_manager_enabled: bool,
    mig_strategy: str,
    per_node_overrides: dict | None = None,
) -> dict:
    """Update MIG/operator config (admin)."""
    body: dict = {"mig_manager_enabled": mig_manager_enabled, "mig_strategy": mig_strategy}
    if per_node_overrides is not None:
        body["per_node_overrides"] = per_node_overrides
    return await request("PUT", "/api/gpu-operator/config", json=body)


@mcp.tool
async def gpu_operator_apply() -> dict:
    """Apply config to the cluster (admin)."""
    return await request("POST", "/api/gpu-operator/apply")


@mcp.tool
async def gpu_operator_values_get() -> dict:
    """Current Helm values."""
    return await request("GET", "/api/gpu-operator/values")


@mcp.tool
async def gpu_operator_values_put(values_yaml: str) -> dict:
    """Replace Helm values + trigger upgrade (admin)."""
    return await request("PUT", "/api/gpu-operator/values", json={"values_yaml": values_yaml})


@mcp.tool
async def gpu_operator_installation_logs() -> dict:
    """Last installation logs."""
    return await request("GET", "/api/gpu-operator/installation-logs")
