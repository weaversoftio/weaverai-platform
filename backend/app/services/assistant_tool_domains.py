"""Registry of the Platform Assistant's tool "domains" -- groupings of `mcp/`
tool names by prefix, used for admin-configurable per-domain enable/disable
toggles (see `assistant_tools.py`'s catalog-filtering logic and
`app/api/assistant.py`'s `/tool-catalog` endpoint).

Kept as its own small module (rather than folded into `assistant_tools.py`)
so the listing endpoints and the `assistant_update_own_settings` meta-tool can
import just the registry without pulling in the fastmcp catalog-build
machinery.

Hand-curated, not derived from `mcp/src/waip_mcp/tools/*.py` filenames --
verified the real prefixes don't map 1:1 onto them: `huggingface.py` tools
start with `hf_`, `registry_creds.py` tools start with `registry_creds_`,
`common_bs_extras.py` has tools starting with both `common_bs_` and
`gateway_`, and `service_tokens.py` mixes `service_token_create`/
`service_token_revoke` (singular) with `service_tokens_list` (plural) -- all
three share the `service_token` prefix, which is what's used here.

`skills_*` is deliberately NOT a domain here -- it's governed by the separate
per-skill allowlist mechanism (see `AssistantSkillEnablement` in
`app/models.py` and the `_READONLY_SKILL_TOOL_NAMES` wrapper in
`assistant_tools.py`), not a domain toggle.

Any real tool name matching no prefix here resolves to `domain_for_tool_name()
-> None`, which callers must treat as "always enabled" -- this matches
today's implicit behavior (everything not explicitly excluded is on), so a
forgotten domain-registry entry fails open to current behavior rather than
silently vanishing. `tests/test_assistant_tools.py` has a registry-completeness
test asserting every real tool name in a live-built catalog matches some
prefix here -- if it fails because a new `mcp/tools/*.py` module was added,
add the missing domain rather than weakening the test.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ToolDomain:
    key: str
    prefixes: tuple[str, ...]
    label: str
    description: str
    default_enabled: bool = True
    source: str = "internal-mcp"  # future: "external-mcp" (see module docstring / plan §7)
    server_id: Optional[str] = None  # future: which installed third-party MCP server


TOOL_DOMAINS: list[ToolDomain] = [
    ToolDomain(
        "clusters", ("clusters_",), "Clusters",
        "Connect/inspect/manage Kubernetes clusters, including gateway and headlamp helpers.",
    ),
    ToolDomain(
        "components", ("components_",), "Apps & Components",
        "Install, configure, and operate catalog components (helm charts) on a cluster.",
    ),
    ToolDomain(
        "inference", ("inference_",), "Inference",
        "Deploy and manage model inference workloads.",
    ),
    ToolDomain(
        "installations", ("installations_",), "Installations",
        "Track and control in-flight or past component installation runs.",
    ),
    ToolDomain(
        "management", ("management_",), "Platform Management",
        "Users/roles, catalog file editing, image scanning/pushing, and other admin operations.",
    ),
    ToolDomain(
        "s3", ("s3_",), "S3 / Object Storage",
        "Browse and manage objects in the platform's S3-compatible (Garage) buckets.",
    ),
    ToolDomain(
        "gpu_operator", ("gpu_operator_",), "GPU Operator",
        "Install, configure, and inspect the NVIDIA GPU Operator.",
    ),
    ToolDomain(
        "huggingface", ("hf_",), "Hugging Face",
        "Download and manage Hugging Face models onto cluster storage.",
    ),
    ToolDomain(
        "registry_creds", ("registry_creds_",), "Registry Credentials",
        "Manage container registry credentials and sync them to namespaces.",
    ),
    ToolDomain(
        "service_tokens", ("service_token",), "Service Tokens",
        "Create, list, and revoke long-lived platform service tokens.",
    ),
    ToolDomain(
        "common_bs", ("common_bs_", "gateway_"), "Bootstrap / Gateway",
        "Common-bootstrap and gateway (HTTPRoute) wiring shared across components.",
    ),
    ToolDomain(
        "apps_bundle", ("apps_bundle_",), "Apps Bundle",
        "Preview and apply catalog app bundles.",
    ),
    ToolDomain(
        "auth", ("auth_",), "Auth",
        "Login/logout/identity helpers for the mcp/ CLI itself.",
    ),
    ToolDomain(
        "mcp_store", ("mcp_store_",), "MCP Store",
        "Browse, install, publish, and audit third-party MCP servers via the platform's MCP Store.",
        default_enabled=False,
    ),
    ToolDomain(
        "cluster_monitoring", ("cluster_monitoring_",), "Cluster Monitoring",
        "CPU, memory, disk, and network usage/throughput for cluster nodes and pods.",
        # Opt-in: depends on kube-prometheus-stack being installed (not on by
        # default), and pushing this on for everyone would also blow the
        # MAX_MCP_TOOLS safety budget together with security_audit/n8n (see
        # assistant_tools.py) -- same rationale as mcp_store below.
        default_enabled=False,
    ),
    ToolDomain(
        "security_audit", ("security_audit_",), "Security Audit",
        "RBAC posture, NetworkPolicy coverage, pod hardening, and CVE image scan findings.",
        # Opt-in: CVE findings depend on trivy-operator being installed (not
        # on by default); see cluster_monitoring's comment re: tool budget.
        default_enabled=False,
    ),
    ToolDomain(
        "n8n", ("n8n_",), "n8n",
        "Create, inspect, and manage n8n workflows and executions on an installed n8n instance.",
        # Opt-in: needs an n8n instance installed + an API key pasted in
        # (Settings > Assistant); see cluster_monitoring's comment re: tool
        # budget -- n8n's 12 tools alone would exceed MAX_MCP_TOOLS if every
        # other domain stayed default-enabled.
        default_enabled=False,
    ),
    # prefixes=() deliberately -- membership isn't prefix-matched against the
    # internal waip_mcp catalog at all. This domain's tools come from the
    # installed dev-mcp server's own McpTool rows (see
    # assistant_external_mcp.build_sdlc_tools / list_dev_mcp_tools), added to
    # the catalog/describe_capabilities separately from domain_for_tool_name().
    ToolDomain(
        "sdlc", (), "SDLC (dev-mcp)",
        "Clone/read/write/commit/push a git repo and manage Gitea PRs/issues via the "
        "platform's installed dev-mcp server -- lets the assistant work like a "
        "code-server against an existing Gitea repo. Opt-in and dev-mcp-specific (not a "
        "generic external-MCP integration): mutating tools (write_file/edit_file/"
        "run_bash/commit_and_push/PR & issue mutations/etc.) always require admin "
        "approval, with zero auto-execute carve-outs.",
        default_enabled=False,
        source="external-mcp",
        server_id="dev-mcp",
    ),
]


def domain_for_tool_name(name: str) -> Optional[ToolDomain]:
    """Longest-prefix match across all domains, so a domain whose prefix is a
    substring of another's (none today, but the registry doesn't assume it)
    never shadows the more specific one."""
    best: Optional[ToolDomain] = None
    best_len = -1
    for domain in TOOL_DOMAINS:
        for prefix in domain.prefixes:
            if name.startswith(prefix) and len(prefix) > best_len:
                best = domain
                best_len = len(prefix)
    return best


def domain_by_key(key: str) -> Optional[ToolDomain]:
    for domain in TOOL_DOMAINS:
        if domain.key == key:
            return domain
    return None
