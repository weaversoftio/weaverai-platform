"""Mark already-running helm releases as installed in the platform DB.

Use case: an app was deployed by hand (or by a previous tooling generation) before the
platform tracked it. The catalog entry exists; pods are healthy; we just want the DB
row to flip to `installation_state="completed"` without re-running `helm upgrade --install`.

Verifies named helm releases exist by reading helm-storage secrets in the namespace.
Re-claim is a no-op when the row is already completed *and* the namespace (and
optional HTTPRoute) still match. A namespace or route move re-verifies and updates.
"""

import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from sqlalchemy.orm import Session

from app import models
from app.services import component_service
from app.services.platform_settings_service import get_default_namespace
from app.services.pipeline_parser import (
    discover_catalog_httproutes,
    parse_pipeline_yaml,
    resolve_main_ui_httproute_name,
)

logger = logging.getLogger(__name__)


def _list_helm_releases(api_client, namespace: str) -> set:
    """Set of helm release names present in `namespace` (lowercased).

    Reads helm-storage secrets (label owner=helm) and parses
    `sh.helm.release.v1.<release>.v<rev>` names.
    """
    from kubernetes import client

    v1 = client.CoreV1Api(api_client)
    secrets = v1.list_namespaced_secret(namespace=namespace, label_selector="owner=helm")
    out: set = set()
    prefix = "sh.helm.release.v1."
    for secret in secrets.items:
        secret_name = (secret.metadata.name or "").lower()
        if not secret_name.startswith(prefix):
            continue
        remaining = secret_name[len(prefix):]
        last_dot_idx = remaining.rfind(".")
        if last_dot_idx <= 0:
            continue
        out.add(remaining[:last_dot_idx])
    return out


def _detect_release_names_from_pipeline(component_dir: Path, component_name: str) -> List[str]:
    """Scan pipeline.yaml `vars` for any *_RELEASE keys (and RELEASE_NAME) and return their default values.

    Falls back to [component_name.lower()] when nothing is declared.
    """
    try:
        pipeline_data = parse_pipeline_yaml(component_dir)
    except Exception:
        return [component_name.lower()]
    vars_section = pipeline_data.get("vars", {}) or {}
    releases: List[str] = []
    for key, defn in vars_section.items():
        if not (key == "RELEASE_NAME" or key.endswith("_RELEASE")):
            continue
        default = None
        if isinstance(defn, dict):
            default = defn.get("default")
        elif isinstance(defn, str):
            default = defn
        if isinstance(default, str) and default.strip():
            releases.append(default.strip().lower())
    if not releases:
        releases = [component_name.lower()]
    seen: set = set()
    deduped: List[str] = []
    for r in releases:
        if r not in seen:
            seen.add(r)
            deduped.append(r)
    return deduped


def claim_existing_release(
    db: Session,
    component_name: str,
    *,
    component_type: str = "components",
    namespace: Optional[str] = None,
    helm_release_names: Optional[List[str]] = None,
    main_ui_route: Optional[str] = None,
    cluster_api_url: Optional[str] = None,
    cluster_token: Optional[str] = None,
) -> models.InfrastructureComponent:
    """Mark an existing helm release as installed without running the install pipeline.

    Verifies every release in `helm_release_names` exists in `namespace`. Re-claim is a
    no-op when the row is already completed and still points at the same namespace (and
    the same ``main_ui_route`` when one is passed). A namespace/route change re-verifies.
    """
    from kubernetes import client

    namespace = namespace or get_default_namespace(db)

    component_info = component_service.get_component_info(component_name, component_type)
    if not component_info:
        raise ValueError(f"Component '{component_name}' not found in catalog '{component_type}'")

    component_dir = component_service.resolve_component_dir(component_name, component_type)
    if not component_dir or not component_dir.exists():
        raise ValueError(f"Catalog directory missing for component '{component_name}'")

    releases = [r.lower() for r in (helm_release_names or _detect_release_names_from_pipeline(component_dir, component_name))]
    if not releases:
        raise ValueError("No helm release names to claim — pipeline.yaml has no RELEASE_NAME and no override was provided")

    existing = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()
    if existing and (existing.installation_state or "").lower() == "completed" and existing.installed_at:
        same_ns = (existing.namespace or "") == namespace
        requested_route = (main_ui_route or "").strip()
        same_route = (not requested_route) or ((existing.ui_httproute_name or "") == requested_route)
        if same_ns and same_route:
            logger.info("claim_existing_release: %s already completed; returning unchanged", component_name)
            return existing
        logger.info(
            "claim_existing_release: %s completed but namespace/route changed (%s/%s -> %s/%s); re-claiming",
            component_name,
            existing.namespace,
            existing.ui_httproute_name,
            namespace,
            requested_route or existing.ui_httproute_name,
        )

    if not cluster_api_url or not cluster_token:
        raise ValueError("cluster_api_url and cluster_token are required to verify helm releases")

    configuration = client.Configuration()
    configuration.host = cluster_api_url.rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = cluster_token
    configuration.verify_ssl = False
    api_client = client.ApiClient(configuration)

    present = _list_helm_releases(api_client, namespace)
    missing = [r for r in releases if r not in present]
    if missing:
        raise LookupError(
            f"Helm release(s) {missing} not found in namespace '{namespace}'. "
            f"Present in this namespace: {sorted(present) or '<none>'}."
        )

    pipeline_data = parse_pipeline_yaml(component_dir)
    has_ui_flag = bool(pipeline_data.get("has_ui"))
    ui_route = (main_ui_route or "").strip() or None
    if has_ui_flag and ui_route is None:
        try:
            discovered = discover_catalog_httproutes(component_dir)
            ui_route, _ = resolve_main_ui_httproute_name(
                has_ui_flag, discovered, None, None, install_context=True
            )
            if isinstance(ui_route, str) and not ui_route.strip():
                ui_route = None
        except Exception:
            ui_route = None

    now = datetime.utcnow()
    if existing:
        component = existing
    else:
        component = models.InfrastructureComponent(
            name=component_name,
            description=component_info.get("description"),
        )
        db.add(component)

    component.version = component_info.get("version", "") or component.version
    component.namespace = namespace
    component.installed_at = now
    component.installation_state = "completed"
    component.installation_progress = 100
    component.installation_started_at = component.installation_started_at or now
    component.installation_completed_at = now
    component.installation_error = None
    if ui_route:
        component.ui_httproute_name = ui_route
    claim_log = (
        f"[claim @ {now.isoformat()}Z] release(s) {releases} verified in namespace '{namespace}'.\n"
    )
    component.installation_logs = ((component.installation_logs or "") + claim_log)[-32000:]

    db.commit()

    if has_ui_flag and component.ui_httproute_name:
        try:
            from app.services.httproute_service import read_httproute_hostname_from_cluster

            hn, err_kind, err_detail = read_httproute_hostname_from_cluster(
                component_name,
                namespace,
                cluster_api_url,
                cluster_token,
                httproute_name=(component.ui_httproute_name or "").strip(),
            )
            if hn and not err_kind:
                component.httproute_hostname = hn
                db.commit()
            elif err_kind:
                logger.info("claim_existing_release: HTTPRoute hostname not yet available for %s: %s", component_name, err_detail)
        except Exception as e:
            logger.warning("claim_existing_release: hostname read failed for %s: %s", component_name, str(e))

    return component
