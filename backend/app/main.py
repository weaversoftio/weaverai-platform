from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from app.database import init_db, SessionLocal, get_db
from app import models
from app.api import clusters, common_bs_components, gateway_components, gateway_models, installations, databases, inference, management, gpu_operator, components, catalog, apps_bundle, registry_credentials, huggingface, model_uploads, backups, database_dumps, config_backups, cluster_monitoring, security_audit, sbom, n8n
from app.api import auth, s3, release_notes, skills, assistant, apppilot, feedback, storage
from app.api.release_notes import get_current_version
from app.api import mcp as mcp_api
from app.api import mcp_proxy as mcp_proxy_api
from app.api import dev_apps
from app.config import settings
from datetime import datetime, timezone
import logging
import os
import re
import urllib3
from app.k8s_tls import K8S_VERIFY_SSL
from starlette.responses import JSONResponse
from app.services import auth_service
from app.services.vaultwarden_link import resolve_vaultwarden_url

# Suppress InsecureRequestWarning only while TLS verification is disabled;
# when K8S_VERIFY_SSL is on we want those warnings to surface.
if not K8S_VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

app = FastAPI(title="WeaverAI Platform API", version=get_current_version())

# Feature flag: gate the entire backup system (Velero app backups + DB dumps).
# Unset = OFF (opt-in). See app/config.py.
BACKUP_ENABLED = settings.backup_flag

# Feature flag: gate the dev-mcp feature (the /api/dev-apps router). Auto-install
# implies this is on too — a deployment that only sets enable_dev_mcp_auto_install
# shouldn't have its own router 404 out from under the entry it just auto-installed.
ENABLE_DEV_MCP = settings.enable_dev_mcp or settings.enable_dev_mcp_auto_install

# Feature flag: gate the Agent Skills feature (the /api/skills router).
# Unset = OFF (opt-in), same as BACKUP_FLAG. See app/config.py.
SKILLS_ENABLED = settings.skills_flag

# Feature flag: gate the Platform Assistant feature (the /api/assistant router).
# Unset = OFF (opt-in), same as BACKUP_FLAG/SKILLS_FLAG. See app/config.py.
ASSISTANT_ENABLED = settings.assistant_flag

# Feature flag: gate the AppPilot feature (the /api/apppilot router).
# Unset = OFF (opt-in), same as ASSISTANT_FLAG. See app/config.py.
APPPILOT_ENABLED = settings.apppilot_flag

# UX feature flags below are pure frontend-additive features over existing endpoints —
# none of them gate an app.include_router(...) call. See app/config.py.
APPS_SECTION_ENABLED = settings.apps_section_flag
SIDEBAR_COLLAPSE_ENABLED = settings.sidebar_collapse_flag
GLOBAL_SEARCH_ENABLED = settings.global_search_flag
CONTEXTUAL_HELP_ENABLED = settings.contextual_help_flag

# CORS origins from settings (comma-separated CORS_ORIGINS). The CORS middleware is
# registered after authz_middleware (below) so it is the OUTERMOST layer: authz's
# own 401/403 responses then carry CORS headers too, instead of reaching a
# cross-origin frontend as an opaque "Network Error".
cors_origins = settings.cors_origins_list


# Read-only app-view surface for `viewer`.
VIEWER_ALLOWED_PREFIXES = (
    "/api/clusters",
    "/api/components",
    "/api/catalog",
    "/api/databases",
    "/api/common-bs/components",
    "/api/gateway/components",
    "/api/inference",
    "/api/huggingface",
    "/api/model-uploads",
    "/api/installations",
    "/api/gpu-operator",
    "/api/mcp",
    "/api/mcp-proxy",
    "/api/release-notes",
    # Reads only. Non-GET is already blocked, so upload/import/
    # attach stay admin-only; this also covers the bridge's own
    # viewer-role token calling /api/skills/agent/*.
    "/api/skills",
)


# Opening an app's UI resolves its URL via POST .../{name}/ensure-httproute. It reads
# the existing route and, only if missing, re-applies the catalog's own httproute.yaml
# for that installed component (no caller-supplied content), so viewers may call it.
_ENSURE_HTTPROUTE_PATH = re.compile(
    r"^/api/(components|common-bs/components|gateway/components|databases)"
    r"/[A-Za-z0-9][A-Za-z0-9._-]*/ensure-httproute$"
)


def _viewer_request_allowed(method: str, path: str) -> bool:
    """Viewer rules: GET/HEAD on the app-view prefixes, plus POST /api/feedback
    and POST .../ensure-httproute (needed to open an app's UI)."""
    # Writes a viewer may make: sending feedback, resolving an app UI's URL.
    if method == "POST" and path == "/api/feedback":
        return True
    if method == "POST" and _ENSURE_HTTPROUTE_PATH.match(path):
        return True
    if method not in ("GET", "HEAD"):
        return False
    return any(path.startswith(prefix) for prefix in VIEWER_ALLOWED_PREFIXES)


@app.middleware("http")
async def authz_middleware(request: Request, call_next):
    """
    Central RBAC enforcement (deny-by-default).

    - `admin`: full access (all methods/paths)
    - `viewer`: read-only (GET/HEAD) and limited to app-view endpoints
    - `apppilot`: any method, but only under ``/api/apppilot``
    - anything else: 403
    """
    path = request.url.path

    # Public endpoints. /api/config is feature-flag booleans (no sensitive data) that
    # App.jsx fetches with a plain fetch() before auth is established, to decide which
    # tabs to render — it never carries an Authorization header, so it must stay public.
    if path.startswith("/api/auth") or path in ("/health", "/", "/api/config"):
        return await call_next(request)

    # CORS preflight
    if request.method == "OPTIONS":
        return await call_next(request)

    if settings.authz_disabled():
        return await call_next(request)

    db = SessionLocal()
    try:
        role_name = None
        user_identity = None

        if auth_service.keycloak_enabled():
            session_id = auth_service.get_session_cookie(request)
            if session_id:
                session = auth_service.get_session(db, session_id)
                if session and auth_service.refresh_session_if_needed(db, session):
                    role_name = session.role
                    user_identity = session

            if not role_name:
                token = auth_service.get_token_from_request(request)
                if token:
                    if token.startswith(auth_service.SERVICE_TOKEN_PREFIX):
                        user = auth_service.authenticate_access_token(db, token=token)
                        if user:
                            role_record = db.query(models.Role).filter(models.Role.id == user.role_id).first()
                            role_name = role_record.name if role_record else None
                            user_identity = user
                    else:
                        try:
                            claims = auth_service.validate_keycloak_token(token)
                            role_name = auth_service.extract_role_from_claims(claims)
                            user_identity = claims
                        except Exception:
                            user = auth_service.authenticate_access_token(db, token=token)
                            if user:
                                role_record = db.query(models.Role).filter(models.Role.id == user.role_id).first()
                                role_name = role_record.name if role_record else None
                                user_identity = user
        else:
            # Local mode: cookie sessions before bearer tokens.
            session_id = auth_service.get_session_cookie(request)
            if session_id:
                session = auth_service.get_session(db, session_id)
                if session:
                    role_name = session.role
                    user_identity = session
            if not role_name:
                token = auth_service.get_token_from_request(request)
                if token:
                    user = auth_service.authenticate_access_token(db, token=token)
                    if user:
                        role_record = db.query(models.Role).filter(models.Role.id == user.role_id).first()
                        role_name = role_record.name if role_record else None
                        user_identity = user

        if not role_name:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

        request.state.user = user_identity
        request.state.role = role_name

        if role_name == "admin":
            return await call_next(request)

        if role_name == "viewer":
            if not _viewer_request_allowed(request.method, path):
                return JSONResponse(status_code=403, content={"detail": "Insufficient permissions"})
            return await call_next(request)

        if role_name == "apppilot":
            if not path.startswith("/api/apppilot"):
                return JSONResponse(status_code=403, content={"detail": "Insufficient permissions"})
            return await call_next(request)

        return JSONResponse(status_code=403, content={"detail": "Insufficient permissions"})
    finally:
        db.close()


# Registered last = outermost, so CORS headers also reach authz's 401/403 replies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# Initialize database
init_db()


SA_TOKEN_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"


def _resolve_self_cluster():
    """Resolve (name, api_url, token) for the platform's own cluster.

    Two sources, in precedence order:
    1. Installer-injected env vars CLUSTER_NAME/CLUSTER_API_URL/CLUSTER_TOKEN
       (explicit override).
    2. The pod's mounted ServiceAccount token, when running in-cluster. Requires
       the pod SA to be cluster-admin (granted by the Helm chart's
       ClusterRoleBinding) for the credential to be usable.

    Returns (name, api_url, token) or None when neither source is available
    (e.g. local dev outside Kubernetes).
    """
    name = settings.cluster_name
    api_url = settings.cluster_api_url
    token = settings.cluster_token
    if name and api_url and token:
        return name, api_url, token

    # Fallback: self-detect from the mounted ServiceAccount.
    if settings.kubernetes_service_host:
        try:
            with open(os.path.join(SA_TOKEN_DIR, "token"), "r") as f:
                token = f.read().strip()
        except OSError:
            return None
        if token:
            return "weaverai", "https://kubernetes.default.svc", token

    return None


@app.on_event("startup")
def auto_register_cluster():
    """Auto-connect the platform's own cluster, skipping the manual wizard.

    The platform runs inside the cluster it manages. Credentials come from
    installer-injected env vars, or are self-detected from the pod's mounted
    cluster-admin ServiceAccount token (see _resolve_self_cluster).
    Idempotent: the DB lives on a retained PVC across reinstalls.
    """
    resolved = _resolve_self_cluster()
    if not resolved:
        return
    name, api_url, token = resolved

    db = SessionLocal()
    logger = logging.getLogger(__name__)
    try:
        existing = db.query(models.Cluster).filter(models.Cluster.name == name).first()
        if existing:
            # Refresh creds (token/secret may be regenerated on reinstall) and
            # make this the single connected cluster.
            existing.api_url = api_url
            existing.token = token
            db.query(models.Cluster).filter(models.Cluster.id != existing.id).update(
                {"is_connected": False}
            )
            existing.is_connected = True
            existing.wizard_completed = True
            db.commit()
            logger.info("Auto-register: refreshed connected cluster %s", name)
            return

        # No row by this name. Respect a manually-connected cluster if present.
        connected = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
        if connected:
            logger.info(
                "Auto-register: skipped, cluster %s already connected", connected.name
            )
            return

        cluster = models.Cluster(
            name=name,
            api_url=api_url,
            token=token,
            is_connected=True,
            wizard_completed=True,
        )
        db.add(cluster)
        db.commit()
        logger.info("Auto-register: created connected cluster %s", name)
    except Exception as e:
        db.rollback()
        logger.error("Auto-register cluster failed: %s", str(e), exc_info=True)
    finally:
        db.close()


@app.on_event("startup")
def run_common_bs_bootstrap_once():
    """Optionally queue common-bs auto-install exactly once per connected cluster."""
    if not settings.enable_common_bs_auto_install:
        return

    db = SessionLocal()
    try:
        cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
        if not cluster or cluster.common_bs_bootstrap_completed:
            return

        result = common_bs_components.queue_auto_install_all_common_bs_components(db)
        logger = logging.getLogger(__name__)
        logger.info(
            "Startup common-bs bootstrap attempted for cluster %s, queued=%s, errors=%s",
            cluster.name,
            len(result.get("queued_components", [])),
            len(result.get("errors", [])),
        )
        cluster.common_bs_bootstrap_completed = True
        db.commit()
    except Exception as e:
        db.rollback()
        logging.getLogger(__name__).error(
            "Failed startup common-bs bootstrap: %s",
            str(e),
            exc_info=True,
        )
    finally:
        db.close()

@app.on_event("startup")
def run_dev_mcp_bootstrap_once():
    """Publish + install the built-in dev-mcp MCP Store entry exactly once per cluster.

    Mirrors run_common_bs_bootstrap_once's one-shot-per-cluster-row gating. dev-mcp is
    just another kind=http McpEntry — this reuses mcp.py's own publish/install helpers
    and the McpEntry/McpInstall tables end to end, no new DB tables.
    """
    if not settings.enable_dev_mcp_auto_install:
        return

    db = SessionLocal()
    logger = logging.getLogger(__name__)
    try:
        cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
        if not cluster or cluster.dev_mcp_bootstrap_completed:
            return
        if not settings.dev_mcp_image:
            logger.warning("dev-mcp bootstrap skipped: DEV_MCP_IMAGE not configured")
            return

        admin_role = db.query(models.Role).filter(models.Role.name == "admin").first()
        if not admin_role:
            logger.warning("dev-mcp bootstrap skipped: no admin role in DB yet")
            return

        if not (settings.dev_mcp_gitea_admin_user and settings.dev_mcp_gitea_admin_password):
            logger.warning(
                "dev-mcp bootstrap: no Gitea admin creds configured — dev-mcp will fail to "
                "mint a Gitea token on session start until DEV_MCP_GITEA_ADMIN_USER/PASSWORD are set"
            )

        # 1. Mint the WAIP admin service token dev-mcp uses to call /api/dev-apps and
        #    /api/components/*. Minted in-process (mirrors auth.py::create_service_token)
        #    since there's no admin user session available at startup. NOT committed
        #    yet — only the token value is needed for step 3's Secret; the DB row is
        #    added but not persisted until every later step below has also succeeded,
        #    so a failed attempt (retried on next restart) never leaks an orphaned,
        #    unrevoked admin-privileged token row.
        from app.services import auth_service

        waip_token = auth_service.generate_service_token()
        service_token_row = models.ServiceToken(
            name="dev-mcp-bootstrap",
            token_hash=auth_service.hash_token(waip_token),
            role_id=admin_role.id,
            created_by_user_id=None,
        )

        # 2. Ensure the target namespace exists before applying the Secret into it.
        #    The install pipeline's own ensure_namespace step runs too late for this —
        #    _start_install (step 4) dispatches the pipeline on a background thread,
        #    so on a genuinely fresh cluster the Secret-apply below would otherwise
        #    race (and lose to) namespace creation.
        from app.services.kubectl_runner import run_kubectl
        from app.services.mcp_catalog import MCP_NAMESPACE

        namespace_yaml = f"apiVersion: v1\nkind: Namespace\nmetadata:\n  name: {MCP_NAMESPACE}\n"
        ok, out = run_kubectl(["apply", "-f", "-"], cluster.api_url, cluster.token, stdin_data=namespace_yaml)
        if not ok:
            raise RuntimeError(f"failed to ensure namespace {MCP_NAMESPACE}: {out}")

        # 3. Create the k8s Secret dev-mcp's pod env references via secretKeyRef —
        #    must exist before the chart install runs. dev-mcp mints its own
        #    per-MCP-session Gitea PAT from these admin creds (see devmcp's
        #    gitea_auth.py) instead of the backend pre-minting one static PAT here.
        secret_yaml = f"""apiVersion: v1
kind: Secret
metadata:
  name: dev-mcp-secrets
  namespace: {MCP_NAMESPACE}
type: Opaque
stringData:
  WAIP_TOKEN: "{waip_token}"
  GITEA_ADMIN_PASSWORD: "{settings.dev_mcp_gitea_admin_password}"
  REGISTRY_USERNAME: "{settings.dev_mcp_registry_username}"
  REGISTRY_PASSWORD: "{settings.dev_mcp_registry_password}"
"""
        ok, out = run_kubectl(["apply", "-f", "-"], cluster.api_url, cluster.token, stdin_data=secret_yaml)
        if not ok:
            raise RuntimeError(f"failed to create dev-mcp-secrets: {out}")

        # 4. Publish + install the McpEntry, reusing mcp.py's own internal helpers verbatim.
        from app.api.mcp import _do_publish, _start_install, _VersionExists

        manifest = {
            "kind": "http",
            "transport": "http",
            "image": settings.dev_mcp_image,
            "env": [
                {"name": "WAIP_TOKEN", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "WAIP_TOKEN"}}},
                {
                    "name": "GITEA_ADMIN_PASSWORD",
                    "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "GITEA_ADMIN_PASSWORD"}},
                },
                {
                    "name": "REGISTRY_USERNAME",
                    "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "REGISTRY_USERNAME"}},
                },
                {
                    "name": "REGISTRY_PASSWORD",
                    "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "REGISTRY_PASSWORD"}},
                },
                {"name": "GITEA_ADMIN_USER", "value": settings.dev_mcp_gitea_admin_user},
                {"name": "GITEA_URL", "value": settings.dev_mcp_gitea_url},
                {"name": "WAIP_BASE_URL", "value": "http://weaverai-platform-backend.platform.svc:9000"},
                {"name": "PLATFORM_BASE_DOMAIN", "value": settings.platform_base_domain},
            ],
            "allowed_roles": ["admin"],
            "tools_introspect": True,
        }
        try:
            _do_publish(db, "dev-mcp", "0.1.0", manifest)
        except _VersionExists:
            pass  # already published at this version; fall through to (re)install
        _start_install(db, "dev-mcp")

        db.add(service_token_row)
        cluster.dev_mcp_bootstrap_completed = True
        db.commit()
        logger.info("dev-mcp bootstrap completed")
    except Exception as e:
        db.rollback()
        logger.error("dev-mcp bootstrap failed: %s", str(e), exc_info=True)
    finally:
        db.close()


@app.on_event("startup")
def bootstrap_skills_once():
    """Seed curated marketplace sources and index any skills already on disk.

    Covers three cases with one pass: a fresh install (curated sources), an
    air-gapped install (seed skills delivered inside the apps catalog), and a
    restored PVC whose skills outlived their DB rows.
    """
    if not SKILLS_ENABLED:
        return
    from app.services import skill_catalog, skill_marketplace

    db = SessionLocal()
    try:
        skill_marketplace.seed_source_repos(db)
        skill_catalog.sync_seed_skills(db)
        skill_catalog.reindex_from_disk(db)
    except Exception as e:
        db.rollback()
        logging.getLogger(__name__).error("Skills bootstrap failed: %s", e, exc_info=True)
    finally:
        db.close()


@app.on_event("startup")
def purge_expired_sessions_on_startup():
    """Drop sessions that expired while no one presented their cookie (see
    auth_service.purge_expired_sessions); later purges run on each new login."""
    logger = logging.getLogger(__name__)
    db = SessionLocal()
    try:
        removed = auth_service.purge_expired_sessions(db)
        if removed:
            logger.info("Purged %d expired sessions on startup", removed)
    except Exception:
        logger.warning("Failed to purge expired sessions on startup", exc_info=True)
    finally:
        db.close()


@app.on_event("startup")
def configure_assistant_mcp_client():
    """Point the in-process waip-mcp client at this same backend via loopback.

    The Platform Assistant (step 2) drives waip-mcp tool calls in-process
    rather than over stdio, so waip_mcp.client needs a base_url — set it once
    here rather than importing waip_mcp at all when the feature is off.
    """
    if not ASSISTANT_ENABLED:
        return
    import waip_mcp.config as waip_mcp_config
    waip_mcp_config.settings.base_url = settings.assistant_internal_base_url.rstrip("/")


@app.on_event("startup")
def start_assistant_task_poller():
    """Launch the standing-background-task poller (see
    app/services/assistant_task_poller.py) once at startup, same
    ASSISTANT_ENABLED gate as configure_assistant_mcp_client above -- no
    reason to run this loop in a process that never registered the
    /api/assistant router in the first place.
    """
    if not ASSISTANT_ENABLED:
        return
    from app.services import assistant_task_poller
    assistant_task_poller.start()


@app.on_event("startup")
def start_sbom_scheduler():
    """Every-N-hours SBOM center vulnerability scan (app/services/sbom_scheduler.py).
    Each worker runs the loop; the sbom_scan_state row lets only one claim a run."""
    from app.services import sbom_scheduler
    sbom_scheduler.start()


@app.on_event("startup")
def sweep_netprobe_namespaces():
    """Delete leftover connectivity-test namespaces (label managed-by=weaverai-netprobe AND
    name weaverai-netprobe-(src|dst)-xxxxxx, older than 30 min) on a background thread."""
    import threading

    from app.services import k8s_netprobe_service
    threading.Thread(target=k8s_netprobe_service.startup_sweep, daemon=True, name="netprobe-sweep").start()


@app.on_event("startup")
def reconcile_stale_dumps():
    """Dump/restore worker threads are in-memory; any row still 'running'/'pending'
    at boot is orphaned by a prior process exit (e.g. OOMKill). Mark them failed."""
    if not BACKUP_ENABLED:
        return
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        dumps = db.query(models.DatabaseDump).filter(
            models.DatabaseDump.status.in_(["running", "pending"])).all()
        for d in dumps:
            d.status = "failed"
            d.error = "Interrupted by backend restart"
            d.completed_at = now
        restores = db.query(models.DatabaseDumpRestore).filter(
            models.DatabaseDumpRestore.status.in_(["running", "pending"])).all()
        for r in restores:
            r.status = "failed"
            r.logs = (r.logs or "") + "\nInterrupted by backend restart"
            r.completed_at = now
        cfg_backups = db.query(models.AppConfigBackup).filter(
            models.AppConfigBackup.status.in_(["running", "pending"])).all()
        for c in cfg_backups:
            c.status = "failed"
            c.error = "Interrupted by backend restart"
            c.completed_at = now
        cfg_restores = db.query(models.AppConfigRestore).filter(
            models.AppConfigRestore.status.in_(["running", "pending"])).all()
        for r in cfg_restores:
            r.status = "failed"
            r.logs = (r.logs or "") + "\nInterrupted by backend restart"
            r.completed_at = now
        if dumps or restores or cfg_backups or cfg_restores:
            db.commit()
            logging.getLogger(__name__).info(
                "Reconciled %d stale dumps, %d stale restores, %d stale config backups, "
                "%d stale config restores on startup",
                len(dumps), len(restores), len(cfg_backups), len(cfg_restores))
    except Exception as e:
        db.rollback()
        logging.getLogger(__name__).error("Dump reconcile failed: %s", e, exc_info=True)
    finally:
        db.close()


# Include routers
app.include_router(clusters.router)
app.include_router(common_bs_components.router)
app.include_router(components.router)
app.include_router(catalog.router)
app.include_router(gateway_components.router)
app.include_router(gateway_models.router)
app.include_router(installations.router)
app.include_router(databases.router)
app.include_router(inference.router)
app.include_router(huggingface.router)
app.include_router(model_uploads.router)
app.include_router(management.router)
app.include_router(gpu_operator.router)
app.include_router(cluster_monitoring.router)
app.include_router(security_audit.router)
# SBOM Security Center: admin-only (router-level require_admin; NOT in VIEWER_ALLOWED_PREFIXES).
app.include_router(sbom.router)
app.include_router(n8n.router)
app.include_router(feedback.router)
app.include_router(storage.router)
app.include_router(apps_bundle.router)
app.include_router(registry_credentials.router)
app.include_router(auth.router)
app.include_router(s3.router)
app.include_router(mcp_api.router)
app.include_router(mcp_proxy_api.router)
if ENABLE_DEV_MCP:
    app.include_router(dev_apps.router)
app.include_router(release_notes.router)
if SKILLS_ENABLED:
    app.include_router(skills.router)
if BACKUP_ENABLED:
    app.include_router(backups.router)
    app.include_router(backups.restores_router)
    app.include_router(database_dumps.router)
    app.include_router(config_backups.router)
if ASSISTANT_ENABLED:
    app.include_router(assistant.router)
if APPPILOT_ENABLED:
    app.include_router(apppilot.router)


@app.get("/")
def root():
    return {"message": "WeaverAI Platform API"}


@app.get("/health")
async def health():
    # async on purpose: runs on the event loop, so probes still answer when the
    # worker thread pool is saturated by slow sync endpoints.
    return {"status": "healthy"}


@app.get("/api/config")
def platform_config(request: Request):
    """Return platform feature flags for the frontend."""
    return {
        "vaultwarden_url": resolve_vaultwarden_url(
            settings.vaultwarden_url,
            request.headers.get("x-forwarded-host") or request.headers.get("host"),
        ),
        "backup_enabled": BACKUP_ENABLED,
        "skills_enabled": SKILLS_ENABLED,
        "skills_marketplace_enabled": SKILLS_ENABLED and settings.skills_marketplace_enabled,
        "assistant_enabled": ASSISTANT_ENABLED,
        "apppilot_enabled": APPPILOT_ENABLED,
        "apps_section_enabled": APPS_SECTION_ENABLED,
        "sidebar_collapse_enabled": SIDEBAR_COLLAPSE_ENABLED,
        "global_search_enabled": GLOBAL_SEARCH_ENABLED,
        "contextual_help_enabled": CONTEXTUAL_HELP_ENABLED,
        "platform_version": get_current_version(),
    }



