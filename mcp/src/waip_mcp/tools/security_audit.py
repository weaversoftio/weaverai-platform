from ..client import request
from ..server import mcp


@mcp.tool
async def security_audit_status() -> dict:
    """Whether trivy-operator (image CVE scanning) is installed."""
    return await request("GET", "/api/security-audit/status")


@mcp.tool
async def security_audit_rbac_findings() -> dict:
    """RBAC over-broad-permission findings (cluster-admin / wildcard bindings)."""
    return await request("GET", "/api/security-audit/rbac")


@mcp.tool
async def security_audit_network_policy_coverage() -> dict:
    """Namespaces with zero NetworkPolicy objects."""
    return await request("GET", "/api/security-audit/network-policies")


@mcp.tool
async def security_audit_workload_hardening() -> dict:
    """Pod/container hardening findings (privileged, non-root, privilege escalation, missing resource limits)."""
    return await request("GET", "/api/security-audit/workload-hardening")


@mcp.tool
async def security_audit_image_vulnerabilities(severity_threshold: str = "HIGH") -> dict:
    """Aggregated per-image vulnerability counts at/above severity_threshold, from trivy-operator scans."""
    return await request(
        "GET",
        "/api/security-audit/image-vulnerabilities",
        params={"severity_threshold": severity_threshold},
    )
