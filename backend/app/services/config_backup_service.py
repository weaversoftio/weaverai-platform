"""App configuration backup / restore service.

Complements ``db_dump_service`` (which backs up an app's *data*) by capturing
how an app is *configured*: its label-scoped Kubernetes **ConfigMaps** and
**Secrets**. The capture is a portable, gzipped multi-document YAML file stored
in the same S3 / Garage target the Velero backups and DB dumps use, so it can
be downloaded, uploaded, and restored — the same lifecycle as a DB dump.

Layers (mirrors ``db_dump_service``):
  * Discovery — installed components are backupable (label-scoped, generic; no
    per-app code needed).
  * Kubernetes helpers — read ConfigMaps/Secrets and re-apply them via the
    python kubernetes client (``CoreV1Api``), reusing ``backup_service``'s
    insecure api-client builder.
  * Storage — reuses ``backup_service.get_target`` / ``s3_client``; objects live
    under ``configs/<app>/<timestamp>.yaml.gz``.
  * Orchestration — DB-backed background backup/restore runners.

Unlike DB dumps this needs no pod exec: config lives in the Kubernetes API, so
capture is a labelled list and restore is create-or-patch.
"""
from __future__ import annotations

import gzip
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import yaml
from sqlalchemy.orm import Session

from app import models
from app.services import backup_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

# Background workers for backup/restore runs (single pass, run-to-completion).
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cfgbackup")

EXT = "yaml.gz"

# Helm stamps this on an app's resources + config; it's the backup scope.
SELECTOR_TEMPLATE = "app.kubernetes.io/instance={release}"

# Secret types that are auto-generated / cluster-managed — never back these up
# or a restore would clobber freshly-minted tokens with stale ones.
_SKIP_SECRET_TYPES = {
    "kubernetes.io/service-account-token",
    "helm.sh/release.v1",
}

# Noisy, resource-version-specific annotations dropped so the YAML re-applies
# cleanly on any cluster.
_DROP_ANNOTATION_PREFIXES = (
    "kubectl.kubernetes.io/last-applied-configuration",
    "meta.helm.sh/",
)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def list_backupable(db: Session) -> List[Dict[str, str]]:
    """Installed components whose Kubernetes config can be backed up.

    Generic: every installed app is eligible (label-scoped). The actual object
    count is only known at capture time.
    """
    out: List[Dict[str, str]] = []
    for comp in db.query(models.InfrastructureComponent).all():
        installed = (comp.status == "installed") or (comp.installation_state == "completed")
        if not installed:
            continue
        out.append({
            "app_name": comp.name,
            "namespace": comp.namespace or get_default_namespace(db),
            "label": comp.name,
        })
    return out


def _resolve_backupable(db: Session, app_name: str) -> Dict[str, str]:
    info = next((b for b in list_backupable(db) if b["app_name"] == app_name), None)
    if info:
        return info
    # Fall back to the component row (may be mid-install) or platform defaults.
    comp = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == app_name).first()
    return {
        "app_name": app_name,
        "namespace": (comp.namespace if comp else None) or get_default_namespace(db),
        "label": app_name,
    }


def selector_for(app_name: str) -> str:
    return SELECTOR_TEMPLATE.format(release=app_name)


# ---------------------------------------------------------------------------
# Kubernetes helpers
# ---------------------------------------------------------------------------

def core_v1(api_url: str, token: str):
    from kubernetes import client
    return client.CoreV1Api(backup_service.build_api_client(api_url, token))


def _clean_meta(md) -> Dict[str, Any]:
    """Strip server-managed metadata so the object re-applies on any cluster."""
    meta: Dict[str, Any] = {"name": md.name, "namespace": md.namespace}
    labels = dict(md.labels or {})
    if labels:
        meta["labels"] = labels
    ann = {
        k: v for k, v in (md.annotations or {}).items()
        if not any(k.startswith(p) for p in _DROP_ANNOTATION_PREFIXES)
    }
    if ann:
        meta["annotations"] = ann
    return meta


def _configmap_to_doc(cm) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": _clean_meta(cm.metadata),
    }
    if cm.data:
        doc["data"] = dict(cm.data)
    if getattr(cm, "binary_data", None):
        doc["binaryData"] = dict(cm.binary_data)
    return doc


def _secret_to_doc(s) -> Dict[str, Any]:
    # s.data values are base64-encoded (as returned by the API) — apply-able as-is.
    doc: Dict[str, Any] = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": _clean_meta(s.metadata),
        "type": s.type or "Opaque",
    }
    if s.data:
        doc["data"] = dict(s.data)
    return doc


def capture_config(api_url: str, token: str, namespace: str, selector: str,
                   name_prefix: Optional[str] = None) -> tuple[bytes, int]:
    """Read the app's ConfigMaps + Secrets and return (gzipped YAML, count).

    Scope is the union of the Helm instance label selector and, when
    ``name_prefix`` is given, objects named ``<prefix>*`` — pipelines often
    create config secrets with plain ``kubectl create secret``, which carries
    no labels (e.g. open-webui's OIDC secrets).
    """
    v1 = core_v1(api_url, token)
    docs: List[Dict[str, Any]] = []
    seen: set = set()

    def _add(kind: str, obj, to_doc) -> None:
        key = (kind, obj.metadata.name)
        if key in seen:
            return
        seen.add(key)
        docs.append(to_doc(obj))

    def _collect(cms, secrets) -> None:
        for cm in (cms.items or []):
            _add("ConfigMap", cm, _configmap_to_doc)
        for s in (secrets.items or []):
            if (s.type or "") in _SKIP_SECRET_TYPES:
                continue
            _add("Secret", s, _secret_to_doc)

    _collect(
        v1.list_namespaced_config_map(namespace=namespace, label_selector=selector),
        v1.list_namespaced_secret(namespace=namespace, label_selector=selector),
    )

    if name_prefix:
        all_cms = v1.list_namespaced_config_map(namespace=namespace)
        all_cms.items = [c for c in (all_cms.items or [])
                         if c.metadata.name.startswith(name_prefix)]
        all_secrets = v1.list_namespaced_secret(namespace=namespace)
        all_secrets.items = [s for s in (all_secrets.items or [])
                             if s.metadata.name.startswith(name_prefix)]
        _collect(all_cms, all_secrets)

    if not docs:
        raise RuntimeError(
            f"No ConfigMaps or Secrets found for selector '{selector}' or name "
            f"prefix '{name_prefix or '-'}' in namespace '{namespace}'. "
            "Nothing to back up."
        )

    text = yaml.safe_dump_all(docs, default_flow_style=False, sort_keys=False)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(text.encode("utf-8"))
    return buf.getvalue(), len(docs)


def apply_config(api_url: str, token: str, namespace: str, data: bytes) -> tuple[int, List[str]]:
    """Re-apply the ConfigMaps/Secrets from a backup archive. Returns (count, logs)."""
    from kubernetes.client.rest import ApiException

    text = gzip.decompress(data).decode("utf-8")
    docs = [d for d in yaml.safe_load_all(text) if d]
    v1 = core_v1(api_url, token)
    log: List[str] = []
    applied = 0

    for doc in docs:
        kind = doc.get("kind")
        name = (doc.get("metadata") or {}).get("name")
        if not name or kind not in ("ConfigMap", "Secret"):
            continue
        # Restore into the target namespace (in-place unless overridden).
        doc.setdefault("metadata", {})["namespace"] = namespace
        try:
            if kind == "ConfigMap":
                try:
                    v1.read_namespaced_config_map(name, namespace)
                    v1.patch_namespaced_config_map(name, namespace, doc)
                except ApiException as exc:
                    if exc.status != 404:
                        raise
                    v1.create_namespaced_config_map(namespace, doc)
            else:  # Secret
                try:
                    v1.read_namespaced_secret(name, namespace)
                    v1.patch_namespaced_secret(name, namespace, doc)
                except ApiException as exc:
                    if exc.status != 404:
                        raise
                    v1.create_namespaced_secret(namespace, doc)
            applied += 1
            log.append(f"applied {kind}/{name}")
        except Exception as exc:  # keep going; report per-object
            log.append(f"FAILED {kind}/{name}: {exc}")

    return applied, log


def _roll_workload(api_url: str, token: str, namespace: str, selector: str, log: List[str]):
    """Delete the app's pods so it picks up the restored config (controllers
    recreate them). Best-effort — a config restore is only useful once the app
    reloads it."""
    try:
        v1 = core_v1(api_url, token)
        pods = v1.list_namespaced_pod(namespace=namespace, label_selector=selector)
        for p in (pods.items or []):
            v1.delete_namespaced_pod(name=p.metadata.name, namespace=namespace)
        log.append(f"Rolled workload pods for selector '{selector}'")
    except Exception as exc:
        log.append(f"Workload roll failed (restart manually to pick up config): {exc}")


# ---------------------------------------------------------------------------
# Storage (reuse the Velero / dumps S3 target)
# ---------------------------------------------------------------------------

def config_object_key(app_name: str) -> str:
    return f"configs/{app_name}/{backup_service._timestamp_suffix()}.{EXT}"


def upload_config(target, key: str, data: bytes) -> int:
    s3 = backup_service.s3_client(target)
    s3.put_object(Bucket=target.bucket, Key=key, Body=io.BytesIO(data))
    return len(data)


def fetch_config(target, key: str) -> bytes:
    s3 = backup_service.s3_client(target)
    return s3.get_object(Bucket=target.bucket, Key=key)["Body"].read()


def delete_config_object(target, key: str) -> None:
    s3 = backup_service.s3_client(target)
    s3.delete_object(Bucket=target.bucket, Key=key)


def _resolve_target(db: Session, target_id: Optional[int]):
    target = backup_service.get_target(db, target_id)
    if target is None:
        target = backup_service.ensure_default_garage_target(db)
    return backup_service.hydrate_target_credentials(db, target)


# ---------------------------------------------------------------------------
# Orchestration — backup
# ---------------------------------------------------------------------------

def create_backup_row(db: Session, app_name: str,
                      target_id: Optional[int] = None) -> models.AppConfigBackup:
    info = _resolve_backupable(db, app_name)
    target = _resolve_target(db, target_id)
    row = models.AppConfigBackup(
        app_name=app_name,
        namespace=info["namespace"],
        label_selector=selector_for(app_name),
        target_id=target.id,
        ext=EXT,
        status="running",
        started_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _run_backup(backup_id: int, api_url: str, token: str):
    from app.database import SessionLocal
    db = SessionLocal()
    try:
        row = db.query(models.AppConfigBackup).filter(
            models.AppConfigBackup.id == backup_id).first()
        if not row:
            return
        target = backup_service.get_target(db, row.target_id)
        target = backup_service.hydrate_target_credentials(db, target, api_url, token)
        try:
            data, count = capture_config(api_url, token, row.namespace, row.label_selector or "",
                                         name_prefix=row.app_name)
            key = config_object_key(row.app_name)
            size = upload_config(target, key, data)
            row.object_key = key
            row.size_bytes = size
            row.resource_count = count
            row.status = "completed"
            row.completed_at = datetime.now(timezone.utc)
        except Exception as exc:
            logger.error("Config backup %s failed: %s", backup_id, exc, exc_info=True)
            row.status = "failed"
            row.error = str(exc)[:4000]
            row.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def start_backup(db: Session, api_url: str, token: str, app_name: str,
                 target_id: Optional[int] = None) -> models.AppConfigBackup:
    row = create_backup_row(db, app_name, target_id=target_id)
    _executor.submit(_run_backup, row.id, api_url, token)
    return row


# ---------------------------------------------------------------------------
# Orchestration — restore
# ---------------------------------------------------------------------------

def create_restore_row(db: Session, backup: models.AppConfigBackup,
                       target_namespace: Optional[str] = None) -> models.AppConfigRestore:
    row = models.AppConfigRestore(
        backup_id=backup.id,
        object_key=backup.object_key,
        app_name=backup.app_name,
        namespace=target_namespace or backup.namespace,
        target_id=backup.target_id,
        status="running",
        started_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _run_restore(restore_id: int, api_url: str, token: str):
    from app.database import SessionLocal
    db = SessionLocal()
    try:
        row = db.query(models.AppConfigRestore).filter(
            models.AppConfigRestore.id == restore_id).first()
        if not row:
            return
        target = backup_service.get_target(db, row.target_id)
        target = backup_service.hydrate_target_credentials(db, target, api_url, token)
        log: List[str] = []
        try:
            if not row.object_key:
                raise RuntimeError("Restore source has no stored object key")
            data = fetch_config(target, row.object_key)
            applied, applied_log = apply_config(api_url, token, row.namespace, data)
            log.extend(applied_log)
            _roll_workload(api_url, token, row.namespace, selector_for(row.app_name), log)
            failures = [ln for ln in applied_log if ln.startswith("FAILED")]
            row.status = "failed" if failures and applied == 0 else "completed"
            log.append(f"Applied {applied} object(s)")
        except Exception as exc:
            logger.error("Config restore %s failed: %s", restore_id, exc, exc_info=True)
            row.status = "failed"
            log.append(f"ERROR: {exc}")
        row.logs = ("\n".join(log))[:6000]
        row.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def start_restore(db: Session, api_url: str, token: str, backup: models.AppConfigBackup,
                  target_namespace: Optional[str] = None) -> models.AppConfigRestore:
    row = create_restore_row(db, backup, target_namespace=target_namespace)
    _executor.submit(_run_restore, row.id, api_url, token)
    return row
