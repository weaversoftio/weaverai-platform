from fastmcp import FastMCP

mcp = FastMCP("waip")


def build() -> FastMCP:
    # Importing tool modules registers their @mcp.tool decorators.
    from .tools import auth, components, installations, apps_bundle, clusters, registry_creds, management, inference, huggingface, gpu_operator, s3, service_tokens, common_bs_extras, mcp_store, skills, cluster_monitoring, security_audit, n8n, _generated  # noqa: F401
    return mcp
