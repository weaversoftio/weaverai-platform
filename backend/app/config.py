"""Typed application configuration.

A single validated source of truth for every environment variable the backend
*process* reads. Declaring them here (with types + defaults) means:

- Invalid/malformed config fails loudly at startup, not deep inside a request.
- `mypy` knows the exact type of each setting, so an agent can't silently
  misuse one.
- backend/README.md's config table is generated from this one file.

Pod-side variables that are injected into generated job scripts (``HF_REPO``,
``HF_LOCAL_DIR``, ``HF_SLUG``, ``HF_REPO_ID``, ``HF_PVC_NAME``, ``HF_REVISION``)
are intentionally NOT here — they are consumed inside Kubernetes jobs, not by
this process.

Migration status: `main.py`, `database.py`, and `auth.py` read from `settings`.
Other service modules still read `os.getenv` directly and are migrated
incrementally; their variables are already declared here so the table stays
complete.
"""

import os
from functools import lru_cache
from typing import List, Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        protected_namespaces=(),
    )

    # --- Core -------------------------------------------------------------
    database_url: str = Field(
        default="sqlite:///./weaverai.db",
        description="SQLAlchemy database URL.",
    )
    # Every API request holds a connection (auth middleware + get_db), so the
    # old SQLAlchemy default (5 + 10, 30 s wait) let a few slow requests starve
    # everything else, including the probes.
    vaultwarden_url: str = Field(
        default="",
        description=(
            "Base URL of Vaultwarden for the app pages' Credentials button. Empty = derive "
            "https://vaultwarden.<platform domain> from the request host; 'off' hides the button."
        ),
    )
    db_pool_size: int = Field(
        default=20,
        ge=1,
        description="Persistent DB connections kept in the pool.",
    )
    db_max_overflow: int = Field(
        default=20,
        ge=0,
        description="Extra DB connections allowed beyond DB_POOL_SIZE under load.",
    )
    db_pool_timeout: int = Field(
        default=10,
        ge=1,
        description="Seconds a request waits for a free DB connection before failing.",
    )
    # Comma-separated in the environment; use `cors_origins_list` to read it.
    cors_origins: str = Field(
        default="http://localhost:3000,http://localhost:5173,http://localhost:5174",
        description="Comma-separated list of allowed CORS origins.",
    )

    default_namespace: str = Field(
        default="platform",
        description=(
            "Seed value for the platform default namespace, used only when the "
            "PlatformSettings row is first created."
        ),
    )

    # --- Feature flags ----------------------------------------------------
    backup_flag: bool = Field(
        default=False,
        description="Gate the backup system (Velero + DB dumps). Off = routers unregistered.",
    )
    enable_common_bs_auto_install: bool = Field(
        default=False,
        description="Run the common-bs bootstrap auto-install once at startup.",
    )
    enable_dev_mcp: bool = Field(
        default=False,
        description="Gate the dev-mcp feature (the /api/dev-apps router). Off = 404, same as "
        "BACKUP_FLAG. Independent of enable_dev_mcp_auto_install below — set this on its own for "
        "a manually-published dev-mcp entry with no auto-bootstrap. enable_dev_mcp_auto_install "
        "implies this is on too, so existing auto-install deployments don't need both set.",
    )
    enable_dev_mcp_auto_install: bool = Field(
        default=False,
        description="Publish+install the built-in dev-mcp MCP Store entry once at startup.",
    )
    dev_mcp_image: str = Field(
        default="",
        description="Pre-built dev-mcp image ref (e.g. <WEAVERAI_REGISTRY_HOST>/weaverai/dev-mcp:0.1.0). "
        "Built/pushed by hand as part of platform packaging — not built by gitea-runner CI.",
    )
    inference_preflight_image: str = Field(
        default="busybox:1.36",
        description="Image for the throwaway pod that checks a local model host path exists "
        "(inference_service._validate_local_model_host_path). The default is a bare Docker Hub "
        "ref, which an air-gapped node cannot pull — set it to the mirrored copy there, e.g. "
        "<WEAVERAI_REGISTRY_HOST>/busybox:1.36.",
    )
    model_import_image: str = Field(
        default="python:3.11-slim",
        description="Image for the model-upload import Job (model_upload_service.start_import_job), "
        "which pip-installs boto3 at runtime to pull the uploaded object out of S3. Same air-gap "
        "caveat as INFERENCE_PREFLIGHT_IMAGE — override with a mirrored copy when there's no PyPI access.",
    )
    model_upload_url_ttl_seconds: int = Field(
        default=21600,
        description="Expiry (seconds) for presigned model-upload PUT/part URLs. Default 6h.",
    )
    model_upload_part_size_mb: int = Field(
        default=256,
        description="Multipart upload chunk size (MB) for direct-to-S3 model uploads.",
    )
    model_upload_dev_s3_endpoint: str = Field(
        default="",
        description="Local dev only: override Garage S3 endpoint for browser presign + backend "
        "calls when running uvicorn on the host (e.g. http://127.0.0.1:3900 with kubectl port-forward). "
        "Import Jobs still use the in-cluster endpoint from garage-credentials.",
    )
    model_upload_direct_archive_enabled: bool = Field(
        default=True,
        description="Allow Model Gallery archive upload via the backend (kubectl cp + node import Job) "
        "when Garage S3 is unavailable. Disable in production clusters that rely on direct-to-S3 uploads.",
    )
    model_upload_direct_archive_max_bytes: int = Field(
        default=100 * 1024**3,
        description="Max archive size (bytes) for direct backend gallery uploads. Default 100 GiB.",
    )
    model_upload_direct_archive_timeout_seconds: int = Field(
        default=6 * 3600,
        description="Max seconds to stream an archive to the import pod and wait for extraction.",
    )
    gallery_models_base_path: str = Field(
        default="/srv/weaver/models",
        description="Root directory on GPU nodes where Model Gallery weights are staged.",
    )
    gallery_vllm_source_image: str = Field(
        default="docker.io/vllm/vllm-openai:latest",
        description="Local vLLM image expected on GPU nodes for Gallery deployments (imagePullPolicy: Never).",
    )
    gallery_vllm_cpu_source_image: str = Field(
        default="public.ecr.aws/q9t5s3a7/vllm-cpu-release-repo:v0.9.0",
        description="Local vLLM CPU image for Gallery deployments with gpu_count=0 (imagePullPolicy: Never). "
        "The standard vllm-openai image is CUDA-only and cannot run without a GPU.",
    )
    gallery_vllm_image_prefix: str = Field(
        default="vllm-openai",
        description="Image name prefix when gallery_use_compat_image_tags is enabled.",
    )
    gallery_use_compat_image_tags: bool = Field(
        default=False,
        description="Tag gallery_vllm_source_image to {prefix}:{model} via ctr before Gallery deploy.",
    )
    gallery_ctr_image: str = Field(
        default="docker.io/rancher/k3s:v1.31.5-k3s1",
        description="Image containing ctr CLI for vLLM presence checks and optional compat image tagging on nodes.",
    )
    gallery_scanner_timeout_seconds: int = Field(
        default=120,
        description="Deadline for Model Gallery filesystem scanner Jobs.",
    )
    gallery_rollout_timeout_seconds: int = Field(
        default=600,
        description="Timeout waiting for Gallery deployment rollout to become available.",
    )
    dev_mcp_gitea_url: str = Field(
        default="http://gitea-http.platform.svc:3000",
        description="In-cluster Gitea URL, passed to dev-mcp's pod so it can mint its own per-session Gitea PATs.",
    )
    dev_mcp_gitea_admin_user: str = Field(
        default="",
        description="Gitea admin username shipped to dev-mcp's pod (see dev_mcp_gitea_url) — dev-mcp "
        "mints its own per-session PAT from these creds rather than the backend minting one at bootstrap.",
    )
    dev_mcp_gitea_admin_password: str = Field(
        default="",
        description="Gitea admin password shipped to dev-mcp's pod, same as dev_mcp_gitea_admin_user.",
    )
    dev_mcp_registry_username: str = Field(
        default="",
        description="OCI registry (Zot) username dev-mcp ships into new Gitea repo Actions secrets "
        "and uses for Registry HTTP API v2 calls. Empty = anonymous (open registries only).",
    )
    dev_mcp_registry_password: str = Field(
        default="",
        description="OCI registry (Zot) password paired with dev_mcp_registry_username.",
    )
    skills_flag: bool = Field(
        default=False,
        description="Gate the Agent Skills feature (the /api/skills router). Off = 404, same as BACKUP_FLAG.",
    )
    skills_marketplace_enabled: bool = Field(
        default=True,
        description="Allow backend-proxied fetching of skill bundles from git repos. Turn off for "
        "air-gapped installs — upload and the bundled seed skills still work.",
    )
    skills_source_allow_private: bool = Field(
        default=False,
        description="Permit skill source repos on private/in-cluster addresses (e.g. the platform's "
        "own Gitea). Bypasses the SSRF guard for .svc hosts only; leave off unless needed.",
    )
    apps_section_flag: bool = Field(
        default=False,
        description="Gate the standalone /apps/* nav section and pages. Off = nav item and "
        "the apps overview page are hidden; the apps-bundle API and its Management-tab entry "
        "point are unaffected either way.",
    )
    sidebar_collapse_flag: bool = Field(
        default=False,
        description="Gate exposing the sidebar rail-collapse toggle. Off = sidebar renders "
        "exactly as today, full width, no toggle.",
    )
    global_search_flag: bool = Field(
        default=False,
        description="Gate the TopBar global search / command-palette overlay (Cmd/Ctrl+K) "
        "and page breadcrumbs. Off = no search entry point, no keyboard listener, no crumbs.",
    )
    contextual_help_flag: bool = Field(
        default=False,
        description="Gate contextual help tooltips on install/config forms. Off = tooltips "
        "render nothing; forms are unchanged.",
    )
    platform_internal_url: str = Field(
        default="http://platform-backend.platform.svc:9000",
        description="In-cluster URL of this backend, handed to the Open WebUI skills tool so it can "
        "call /api/skills/agent/* back. Must be reachable from the Open WebUI pod.",
    )
    assistant_flag: bool = Field(
        default=False,
        description="Gate the Platform Assistant feature (the /api/assistant router). Off = 404, "
        "same as BACKUP_FLAG/SKILLS_FLAG.",
    )
    apppilot_flag: bool = Field(
        default=False,
        description="Gate the AppPilot feature (the /api/apppilot router). Off = 404, same as ASSISTANT_FLAG.",
    )
    assistant_internal_base_url: str = Field(
        default="http://127.0.0.1:9000",
        description="Loopback base URL the Platform Assistant uses to drive waip-mcp tool calls "
        "against this same backend process. Backend listens on :9000 per backend/Dockerfile.",
    )
    assistant_task_poll_seconds: int = Field(
        default=15,
        description="How often (seconds) the AssistantTask poller checks for due standing background "
        "tasks. Per-worker jitter (0 to half this value) is added on top to desync multiple uvicorn "
        "workers' poll loops -- load-efficiency only, not a correctness dependency (the atomic claim "
        "query is what makes concurrent pollers safe).",
    )
    assistant_task_lease_seconds: int = Field(
        default=900,
        description="How long an AssistantTask's claim_status='running' lease is honored before the "
        "poller's reclaim sweep resets it to idle -- guards against a worker dying mid-run and "
        "orphaning the claim forever.",
    )
    platform_base_domain: str = Field(
        default="",
        description="Base domain used to derive HTTPROUTE_HOSTNAME defaults for agent-published apps.",
    )
    weaverai_local_login_enabled: bool = Field(
        default=True,
        description="Allow local admin/password login alongside OIDC.",
    )
    weaverai_auto_register_cluster: bool = Field(
        default=False,
        description="Auto-register the in-cluster cluster at startup (skip Add-cluster wizard).",
    )
    k8s_verify_ssl: bool = Field(
        default=False,
        description="Verify TLS on Kubernetes API calls.",
    )

    # --- Outbound mail (serving alert rules) ------------------------------
    smtp_host: str = Field(
        default="",
        description="SMTP host for serving-alert mail. Unset = mail is not sent "
        "(rules still show on the Monitoring card).",
    )
    smtp_port: int = Field(
        default=587,
        description="SMTP port for serving-alert mail.",
    )
    smtp_user: str = Field(
        default="",
        description="Optional SMTP username.",
    )
    smtp_password: str = Field(
        default="",
        description="Optional SMTP password.",
    )
    smtp_from: str = Field(
        default="",
        description="From: address for serving-alert mail. Falls back to smtp_user, "
        "then weaverai@localhost.",
    )
    smtp_starttls: bool = Field(
        default=True,
        description="Use STARTTLS on the SMTP connection (typical for port 587).",
    )
    feedback_notify_to: str = Field(
        default="",
        description="Comma-separated recipients for in-app feedback notifications (also needs the "
        "SMTP settings above). Admin-saved recipients override this. Unset = feedback is stored "
        "but not emailed.",
    )

    # --- SBOM Security Center (/api/sbom) ----------------------------------
    sbom_osv_api_url: str = Field(
        default="https://api.osv.dev",
        description="OSV.dev API base used to match SBOM components against known vulnerabilities. "
        "Air-gapped installs without outbound access get analysis_status=error with a readable message.",
    )
    sbom_pypi_url: str = Field(
        default="https://pypi.org",
        description="PyPI base used to list published versions when verifying a recommended fix.",
    )
    sbom_npm_registry_url: str = Field(
        default="https://registry.npmjs.org",
        description="npm registry base used to list published versions when verifying a recommended fix.",
    )
    sbom_go_proxy_url: str = Field(
        default="https://proxy.golang.org",
        description="Go module proxy base used to list published versions when verifying a recommended fix.",
    )
    sbom_trivy_path: str = Field(
        default="trivy",
        description="Path (or PATH-resolved name) of the trivy binary used to generate image SBOMs.",
    )
    sbom_scan_timeout_sec: int = Field(
        default=600,
        ge=10,
        description="Timeout (seconds) for a single `trivy image` SBOM generation run.",
    )
    sbom_registry_host: str = Field(
        default="",
        description="Override the OCI registry host the SBOM center lists images from. Empty = the "
        "connected cluster's default_image_registry, else WEAVERAI_REGISTRY_HOST.",
    )
    sbom_auto_scan_interval_hours: float = Field(
        default=6.0,
        ge=0,
        description="How often the SBOM center automatically re-imports cluster SBOMs and re-checks "
        "every product against OSV. 0 disables the schedule (Run now still works).",
    )

    # --- Security Center: Kubernetes permissions & isolation --------------
    # (/api/security-audit/posture + /connectivity-test; k8s_posture_service / k8s_netprobe_service)
    k8s_netprobe_image: str = Field(
        default="",
        description="Image for the connectivity-test probe/canary pods (needs busybox sh, nc, httpd). "
        "Same mirrored image as INFERENCE_PREFLIGHT_IMAGE on air-gapped installs. "
        "Empty = <WEAVERAI_REGISTRY_HOST>/busybox:1.36.",
    )
    k8s_netprobe_max_targets: int = Field(
        default=60,
        ge=1,
        le=500,
        description="Max Service ports the connectivity test probes from its temporary namespace.",
    )
    k8s_netprobe_timeout_sec: int = Field(
        default=300,
        ge=60,
        le=1800,
        description="Overall timeout (seconds) for one connectivity test run.",
    )

    # --- In-cluster identity / auto-registration --------------------------
    kubernetes_service_host: Optional[str] = Field(
        default=None,
        description="Set by Kubernetes when running in-cluster (presence check).",
    )
    cluster_name: Optional[str] = Field(default=None)
    cluster_api_url: Optional[str] = Field(default=None)
    cluster_token: Optional[str] = Field(default=None)
    weaverai_cluster_name: str = Field(default="")

    # --- Keycloak / OIDC --------------------------------------------------
    keycloak_realm: str = Field(default="weaverai")
    keycloak_client_id: str = Field(default="weaverai-platform")
    keycloak_client_secret: str = Field(default="")
    keycloak_scheme: str = Field(default="http")
    keycloak_public_url: Optional[str] = Field(default=None)
    keycloak_issuer_url: str = Field(default="")
    keycloak_internal_issuer_url: str = Field(default="")
    keycloak_admin_svc_secret: str = Field(default="")
    oidc_redirect_uri: str = Field(default="")
    keycloak_password_login_enabled: bool = Field(
        default=False,
        description="Allow POST /api/auth/password-login: email/username + password sign-in against "
        "Keycloak (Resource Owner Password grant on KEYCLOAK_CLIENT_ID, which needs "
        "directAccessGrantsEnabled). Only effective when Keycloak SSO is configured.",
    )

    # --- Sessions / tokens ------------------------------------------------
    session_secret_key: Optional[str] = Field(
        default=None,
        description="OIDC session signing key. Random per-process if unset.",
    )
    session_ttl_seconds: int = Field(default=8 * 3600)
    weaverai_access_ttl_seconds: int = Field(default=900)
    weaverai_refresh_ttl_seconds: int = Field(default=86400)
    weaverai_password_pbkdf2_iterations: int = Field(default=390000)

    # --- Local admin bootstrap -------------------------------------------
    weaverai_admin_username: str = Field(default="admin")
    weaverai_admin_password: str = Field(default="admin")

    # --- Catalog / paths / misc ------------------------------------------
    weaverai_registry_host: str = Field(
        default="weaverai-registry.local",
        description="Host of the in-cluster OCI registry that catalog manifests reference and the "
        "platform pushes images to (apps bundle import, management image push, AppPilot/app "
        "catalog image defaults, SBOM listing fallback, MCP Store hostAlias, default helper images).",
    )
    weaverai_catalog_root: str = Field(default="")
    weaverai_release_notes_path: str = Field(default="")
    weaverai_shared_models_storage_class: str = Field(default="")
    weaverai_cluster_overview_k8s_timeout_seconds: int = Field(default=1)
    weaverai_hf_index_max_seconds: float = Field(default=90.0)
    registry_credentials_fernet_key: str = Field(default="")

    @model_validator(mode="after")
    def _derive_registry_defaults(self) -> "Settings":
        """Image defaults that live in the platform registry follow WEAVERAI_REGISTRY_HOST."""
        if not self.k8s_netprobe_image:
            self.k8s_netprobe_image = f"{self.weaverai_registry_host}/busybox:1.36"
        return self

    @property
    def cors_origins_list(self) -> List[str]:
        """CORS_ORIGINS split into a clean list of origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @staticmethod
    def authz_disabled() -> bool:
        """Whether the RBAC middleware is bypassed (dev/test only).

        Read live from the environment on every call — this is a request-time
        toggle that tests flip per-case, so it must NOT be frozen at import.
        """
        return os.getenv("WEAVERAI_DISABLE_AUTHZ", "").strip() == "1"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide Settings singleton (cached)."""
    return Settings()


# Module-level convenience instance. Import `settings` for read-only access.
settings = get_settings()
