"""Backup & restore service — drives Velero via its CRDs through the python
kubernetes client (same pattern as the rest of the platform).

The module is split into:
  * Pure builders/parsers (no cluster, no DB) — easy to unit test.
  * Kubernetes helpers — create/get/list/delete Velero CRs via CustomObjectsApi.
  * S3 helpers — download/extract/import ``.weaverbackup`` archives via boto3.
  * Orchestration — DB-backed background backup/restore runners.
"""
from __future__ import annotations

import io
import logging
import tarfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app import models
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

# Background pollers for in-flight Velero CRs (one thread pool, like installs).
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="backup")

# Group/version for the upstream CSI external-snapshotter CRDs.
SNAPSHOT_GROUP = "snapshot.storage.k8s.io"
SNAPSHOT_VERSION = "v1"


# Namespace where Velero (and its CRs) live.
VELERO_NAMESPACE = "velero"
VELERO_GROUP = "velero.io"
VELERO_VERSION = "v1"

# Default Garage store. NOTE: region must match Garage's configured s3_region
# (garage.toml). The platform's Garage uses "us-east-1"; a mismatch makes the
# Velero BackupStorageLocation "Unavailable" (AuthorizationHeaderMalformed).
# Verified end-to-end against the real Garage on 2026-06-01.
DEFAULT_BUCKET = "weaverai-backups"
GARAGE_ENDPOINT = "http://garage.platform.svc:3900"
GARAGE_REGION = "us-east-1"

# Secret the garage common-bs component writes its generated S3 key into (in
# the admin-configured default namespace -- see get_default_namespace).
# Consumers (db-dumps, Velero, DCS) read credentials from here so nothing is
# hardcoded and the platform self-heals once Garage is up.
GARAGE_CREDENTIALS_SECRET = "garage-credentials"


# ---------------------------------------------------------------------------
# Pure builders / parsers
# ---------------------------------------------------------------------------

def parse_label_selector(selector: Optional[str]) -> Optional[Dict[str, Any]]:
    """Convert a ``k=v,k2=v2`` selector string into a Velero LabelSelector dict.

    Returns ``None`` for an empty/None selector (meaning: do not scope by label).
    """
    if not selector:
        return None
    match_labels: Dict[str, str] = {}
    for part in selector.split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        match_labels[key.strip()] = value.strip()
    if not match_labels:
        return None
    return {"matchLabels": match_labels}


def _backup_spec(
    namespace: str,
    label_selector: Optional[str],
    mode: str,
    storage_location: str,
    ttl: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the Velero Backup *spec* shared by Backup and Schedule.template."""
    spec: Dict[str, Any] = {
        "includedNamespaces": [namespace],
        "storageLocation": storage_location,
    }
    sel = parse_label_selector(label_selector)
    if sel:
        spec["labelSelector"] = sel
    if mode == "csi":
        spec["defaultVolumesToFsBackup"] = False
        spec["snapshotVolumes"] = True
    else:  # fs (Kopia) — the always-available default
        spec["defaultVolumesToFsBackup"] = True
    if ttl:
        spec["ttl"] = ttl
    return spec


def build_backup_cr(
    name: str,
    namespace: str,
    label_selector: Optional[str],
    mode: str,
    storage_location: str,
    ttl: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a Velero ``Backup`` custom resource."""
    return {
        "apiVersion": f"{VELERO_GROUP}/{VELERO_VERSION}",
        "kind": "Backup",
        "metadata": {"name": name, "namespace": VELERO_NAMESPACE},
        "spec": _backup_spec(namespace, label_selector, mode, storage_location, ttl),
    }


def build_schedule_cr(
    name: str,
    cron: str,
    namespace: str,
    label_selector: Optional[str],
    mode: str,
    storage_location: str,
    ttl: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a Velero ``Schedule`` custom resource."""
    return {
        "apiVersion": f"{VELERO_GROUP}/{VELERO_VERSION}",
        "kind": "Schedule",
        "metadata": {"name": name, "namespace": VELERO_NAMESPACE},
        "spec": {
            "schedule": cron,
            "template": _backup_spec(namespace, label_selector, mode, storage_location, ttl),
        },
    }


def build_restore_cr(
    name: str,
    backup_name: str,
    namespace_mapping: Optional[Dict[str, str]] = None,
    existing_resource_policy: str = "update",
) -> Dict[str, Any]:
    """Build a Velero ``Restore`` custom resource."""
    spec: Dict[str, Any] = {
        "backupName": backup_name,
        "existingResourcePolicy": existing_resource_policy,
    }
    if namespace_mapping:
        spec["namespaceMapping"] = namespace_mapping
    return {
        "apiVersion": f"{VELERO_GROUP}/{VELERO_VERSION}",
        "kind": "Restore",
        "metadata": {"name": name, "namespace": VELERO_NAMESPACE},
        "spec": spec,
    }


def build_bsl_cr(
    name: str,
    bucket: str,
    endpoint: str,
    region: str,
    credential_secret: str,
    credential_key: str = "cloud",
) -> Dict[str, Any]:
    """Build a Velero ``BackupStorageLocation`` custom resource (AWS/S3 provider)."""
    return {
        "apiVersion": f"{VELERO_GROUP}/{VELERO_VERSION}",
        "kind": "BackupStorageLocation",
        "metadata": {"name": name, "namespace": VELERO_NAMESPACE},
        "spec": {
            "provider": "aws",
            "objectStorage": {"bucket": bucket},
            "config": {
                "region": region,
                "s3Url": endpoint,
                "s3ForcePathStyle": "true",
            },
            "credential": {"name": credential_secret, "key": credential_key},
        },
    }


_PHASE_MAP = {
    "New": "running",
    "InProgress": "running",
    "WaitingForPluginOperations": "running",
    "Finalizing": "running",
    "Completed": "completed",
    "PartiallyFailed": "partial",
    "Failed": "failed",
    "FailedValidation": "failed",
}


def map_velero_phase(phase: Optional[str]) -> str:
    """Map a Velero CR ``status.phase`` to our backup/restore status string."""
    if not phase:
        return "pending"
    return _PHASE_MAP.get(phase, "running")


# ---------------------------------------------------------------------------
# .weaverbackup archive (gzip tar of the backup's S3 objects)
# ---------------------------------------------------------------------------

def velero_backup_prefix(backup_name: str) -> str:
    """The S3 key prefix under which Velero stores a backup's objects."""
    return f"backups/{backup_name}/"


def pack_objects(objects: Dict[str, bytes]) -> bytes:
    """Pack ``{s3_key: bytes}`` into a single gzip tarball (member name = key)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for key in sorted(objects):
            payload = objects[key]
            info = tarfile.TarInfo(name=key)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def unpack_objects(data: bytes) -> Dict[str, bytes]:
    """Inverse of :func:`pack_objects`."""
    objects: Dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            extracted = tar.extractfile(member)
            objects[member.name] = extracted.read() if extracted else b""
    return objects


def _list_keys(s3, bucket: str, prefix: str) -> List[str]:
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return [obj["Key"] for obj in resp.get("Contents", [])]


def download_backup_archive(s3, bucket: str, backup_name: str) -> bytes:
    """Stream every object of ``backup_name`` from the bucket into a tarball."""
    prefix = velero_backup_prefix(backup_name)
    keys = _list_keys(s3, bucket, prefix)
    if not keys:
        raise FileNotFoundError(
            f"No objects found for backup '{backup_name}' in bucket '{bucket}'"
        )
    objects: Dict[str, bytes] = {}
    for key in keys:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"]
        objects[key] = body.read()
    return pack_objects(objects)


def import_backup_archive(s3, bucket: str, data: bytes) -> str:
    """Unpack a ``.weaverbackup`` tarball back into the bucket.

    Returns the backup name (the ``backups/<name>/`` segment) so Velero can see
    it. Raises ``ValueError`` if the archive does not look like a Velero backup.
    """
    objects = unpack_objects(data)
    if not objects:
        raise ValueError("Empty or invalid backup archive")

    names = set()
    for key in objects:
        parts = key.split("/")
        if len(parts) >= 3 and parts[0] == "backups":
            names.add(parts[1])
    if len(names) != 1:
        raise ValueError(
            f"Archive must contain exactly one backup, found: {sorted(names)}"
        )

    for key, payload in objects.items():
        s3.put_object(Bucket=bucket, Key=key, Body=io.BytesIO(payload))
    return names.pop()


# ---------------------------------------------------------------------------
# Scope resolution (app -> namespace + label selector)
# ---------------------------------------------------------------------------

def resolve_scope(db: Session, app_name: str) -> Dict[str, str]:
    """Map an app/database/inference name to its backup scope.

    Returns ``{"namespace", "label_selector", "kind"}``.

    * Inference deployments are labelled ``app=<name>`` in their own namespace.
    * common-bs apps / databases are Helm releases stamped with
      ``app.kubernetes.io/instance=<release>`` (the backup selector).
    * Unknown names fall back to the ``platform`` namespace with the instance
      selector — Velero will simply back up nothing if it matches no resources.
    """
    inference = (
        db.query(models.InferenceDeployment)
        .filter(models.InferenceDeployment.name == app_name)
        .first()
    )
    if inference:
        return {
            "namespace": inference.namespace or "inference",
            "label_selector": f"app={app_name}",
            "kind": "inference",
        }

    component = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == app_name)
        .first()
    )
    namespace = (component.namespace if component and component.namespace else get_default_namespace(db))
    return {
        "namespace": namespace,
        "label_selector": f"app.kubernetes.io/instance={app_name}",
        "kind": "app",
    }


# ---------------------------------------------------------------------------
# CSI / VolumeSnapshotClass detection
# ---------------------------------------------------------------------------

def detect_volume_snapshot_classes(custom_api) -> List[str]:
    """Return the names of VolumeSnapshotClasses on the cluster (CSI snapshots).

    Returns an empty list when the CRD is absent or none are defined.
    """
    try:
        resp = custom_api.list_cluster_custom_object(
            group=SNAPSHOT_GROUP,
            version=SNAPSHOT_VERSION,
            plural="volumesnapshotclasses",
        )
    except Exception:
        return []
    return [
        item.get("metadata", {}).get("name")
        for item in resp.get("items", [])
        if item.get("metadata", {}).get("name")
    ]


def csi_available(custom_api) -> bool:
    """True when at least one VolumeSnapshotClass exists (CSI snapshot mode usable)."""
    return len(detect_volume_snapshot_classes(custom_api)) > 0


# ---------------------------------------------------------------------------
# Kubernetes client helpers (Velero CRDs via CustomObjectsApi)
# ---------------------------------------------------------------------------

_PLURALS = {
    "Backup": "backups",
    "Schedule": "schedules",
    "Restore": "restores",
    "BackupStorageLocation": "backupstoragelocations",
}


def build_api_client(api_url: str, token: str):
    """Build an insecure kubernetes ApiClient (matches cluster_service)."""
    from kubernetes import client

    configuration = client.Configuration()
    configuration.host = api_url.rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = token
    configuration.verify_ssl = False
    return client.ApiClient(configuration)


def custom_api(api_url: str, token: str):
    from kubernetes import client

    return client.CustomObjectsApi(build_api_client(api_url, token))


def core_api(api_url: str, token: str):
    from kubernetes import client

    return client.CoreV1Api(build_api_client(api_url, token))


def create_velero_cr(api, body: Dict[str, Any]) -> Dict[str, Any]:
    """Create a Velero CR (Backup/Schedule/Restore/BSL) in the velero namespace."""
    plural = _PLURALS[body["kind"]]
    return api.create_namespaced_custom_object(
        group=VELERO_GROUP, version=VELERO_VERSION,
        namespace=VELERO_NAMESPACE, plural=plural, body=body,
    )


def get_velero_cr(api, kind: str, name: str) -> Dict[str, Any]:
    return api.get_namespaced_custom_object(
        group=VELERO_GROUP, version=VELERO_VERSION, namespace=VELERO_NAMESPACE,
        plural=_PLURALS[kind], name=name,
    )


def delete_velero_cr(api, kind: str, name: str) -> None:
    api.delete_namespaced_custom_object(
        group=VELERO_GROUP, version=VELERO_VERSION, namespace=VELERO_NAMESPACE,
        plural=_PLURALS[kind], name=name,
    )


GARAGE_HOSTNAME_PREFIX = "garage-api"


def resolve_public_endpoint(db: Session, target: "models.BackupStorageTarget") -> str:
    """Browser-facing S3 endpoint for a storage target.

    ``target.endpoint`` is the in-cluster address (used by Jobs/pods running
    inside the cluster). For presigned URLs handed to a browser, SigV4 signs
    the ``Host`` header and the browser cannot resolve cluster-internal DNS,
    so a garage target must be resolved to the public Gateway route
    (``https://garage-api.<gateway-domain>``) instead. External S3 targets
    already have a publicly-reachable endpoint, so they pass through unchanged.
    """
    if target.type != "garage":
        return target.endpoint

    from app.services.httproute_service import get_installed_gateway

    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()  # noqa: E712
    if cluster:
        gw = get_installed_gateway(cluster.api_url, cluster.token, get_default_namespace(db))
        if gw:
            pattern = gw.get("hostname_pattern") or ""
            if pattern.startswith("*."):
                return f"https://{GARAGE_HOSTNAME_PREFIX}.{pattern[2:]}"
            if pattern:
                return f"https://{GARAGE_HOSTNAME_PREFIX}.{pattern}"
    return target.endpoint


def s3_client(target: "models.BackupStorageTarget"):
    """Build a boto3 S3 client for a storage target (path-style addressing)."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=target.endpoint,
        region_name=target.region,
        aws_access_key_id=target.access_key,
        aws_secret_access_key=target.secret_key,
        config=Config(s3={"addressing_style": "path"}),
    )


# ---------------------------------------------------------------------------
# Storage-target selection
# ---------------------------------------------------------------------------

def get_default_target(db: Session) -> Optional["models.BackupStorageTarget"]:
    """Return the default storage target, or the first one if none is flagged."""
    default = (
        db.query(models.BackupStorageTarget)
        .filter(models.BackupStorageTarget.is_default == True)  # noqa: E712
        .first()
    )
    if default:
        return default
    return db.query(models.BackupStorageTarget).first()


def get_target(db: Session, target_id: Optional[int]) -> Optional["models.BackupStorageTarget"]:
    if target_id is None:
        return get_default_target(db)
    return (
        db.query(models.BackupStorageTarget)
        .filter(models.BackupStorageTarget.id == target_id)
        .first()
    )


# ---------------------------------------------------------------------------
# Status sync
# ---------------------------------------------------------------------------

def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def sync_backup_status(db: Session, backup: "models.AppBackup", api) -> "models.AppBackup":
    """Fetch the Velero Backup CR and reconcile the AppBackup row's status."""
    try:
        cr = get_velero_cr(api, "Backup", backup.velero_backup_name)
    except Exception as exc:  # CR may not exist yet
        logger.warning("Could not fetch Backup CR %s: %s", backup.velero_backup_name, exc)
        return backup

    status = (cr or {}).get("status", {}) or {}
    backup.status = map_velero_phase(status.get("phase"))

    progress = status.get("progress") or {}
    total_bytes = progress.get("totalBytes")
    if total_bytes:
        backup.size_bytes = int(total_bytes)

    completion = _parse_ts(status.get("completionTimestamp"))
    if completion:
        backup.completed_at = completion
    elif backup.status in ("completed", "partial", "failed") and not backup.completed_at:
        backup.completed_at = datetime.now(timezone.utc)

    if backup.status in ("failed", "partial"):
        parts = list(status.get("validationErrors") or [])
        if status.get("failureReason"):
            parts.append(str(status["failureReason"]))
        if status.get("warnings"):
            parts.append(f"warnings={status['warnings']}")
        backup.error = "; ".join(str(p) for p in parts) or backup.error or backup.status

    db.commit()
    db.refresh(backup)
    return backup


def sync_restore_status(db: Session, restore: "models.RestoreJob", api) -> "models.RestoreJob":
    """Fetch the Velero Restore CR and reconcile the RestoreJob row's status."""
    try:
        cr = get_velero_cr(api, "Restore", restore.velero_restore_name or "")
    except Exception as exc:
        logger.warning("Could not fetch Restore CR %s: %s", restore.velero_restore_name, exc)
        return restore

    status = (cr or {}).get("status", {}) or {}
    restore.status = map_velero_phase(status.get("phase"))
    if restore.status in ("completed", "partial", "failed") and not restore.completed_at:
        restore.completed_at = _parse_ts(status.get("completionTimestamp")) or datetime.now(timezone.utc)
    errors = status.get("validationErrors") or status.get("errors")
    if errors:
        restore.logs = (restore.logs or "") + "\n" + "; ".join(str(e) for e in (errors if isinstance(errors, list) else [errors]))
    db.commit()
    db.refresh(restore)
    return restore


def _timestamp_suffix() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------------------
# Orchestration: create Backup / Schedule / Restore (sync part, injectable api)
# ---------------------------------------------------------------------------

def create_backup(
    db: Session,
    api,
    app_name: str,
    mode: str = "fs",
    target_id: Optional[int] = None,
) -> "models.AppBackup":
    """Resolve scope, create a Velero Backup CR, and record an AppBackup row."""
    target = get_target(db, target_id)
    if target is None:
        raise ValueError("No backup storage target configured")

    # CSI is opt-in and only valid when a VolumeSnapshotClass exists.
    if mode == "csi" and not csi_available(api):
        logger.info("CSI requested but no VolumeSnapshotClass found; using fs mode")
        mode = "fs"

    scope = resolve_scope(db, app_name)
    velero_name = f"{app_name}-{_timestamp_suffix()}"
    cr = build_backup_cr(
        name=velero_name,
        namespace=scope["namespace"],
        label_selector=scope["label_selector"],
        mode=mode,
        storage_location=target.name,
    )
    create_velero_cr(api, cr)

    backup = models.AppBackup(
        app_name=app_name,
        namespace=scope["namespace"],
        label_selector=scope["label_selector"],
        velero_backup_name=velero_name,
        mode=mode,
        target_id=target.id,
        status="running",
        started_at=datetime.now(timezone.utc),
    )
    db.add(backup)
    db.commit()
    db.refresh(backup)
    return backup


def create_schedule(
    db: Session,
    api,
    app_name: str,
    cron: str,
    mode: str = "fs",
    target_id: Optional[int] = None,
    ttl: Optional[str] = "720h0m0s",
) -> "models.BackupSchedule":
    """Create a Velero Schedule CR and record a BackupSchedule row."""
    target = get_target(db, target_id)
    if target is None:
        raise ValueError("No backup storage target configured")
    if mode == "csi" and not csi_available(api):
        mode = "fs"

    scope = resolve_scope(db, app_name)
    velero_name = f"{app_name}-sched"
    cr = build_schedule_cr(
        name=velero_name, cron=cron, namespace=scope["namespace"],
        label_selector=scope["label_selector"], mode=mode,
        storage_location=target.name, ttl=ttl,
    )
    create_velero_cr(api, cr)

    schedule = models.BackupSchedule(
        app_name=app_name, namespace=scope["namespace"],
        label_selector=scope["label_selector"], cron=cron, mode=mode,
        target_id=target.id, ttl=ttl, enabled=True, velero_schedule_name=velero_name,
    )
    db.add(schedule)
    db.commit()
    db.refresh(schedule)
    return schedule


def create_restore(
    db: Session,
    api,
    source_backup_name: str,
    target_namespace: Optional[str] = None,
    mode: str = "in_place",
    target_cluster_id: Optional[int] = None,
) -> "models.RestoreJob":
    """Create a Velero Restore CR and record a RestoreJob row."""
    velero_name = f"{source_backup_name}-restore-{_timestamp_suffix()}"

    namespace_mapping = None
    backup_row = (
        db.query(models.AppBackup)
        .filter(models.AppBackup.velero_backup_name == source_backup_name)
        .first()
    )
    if target_namespace and backup_row and target_namespace != backup_row.namespace:
        namespace_mapping = {backup_row.namespace: target_namespace}

    cr = build_restore_cr(
        name=velero_name, backup_name=source_backup_name,
        namespace_mapping=namespace_mapping,
    )
    create_velero_cr(api, cr)

    restore = models.RestoreJob(
        source_backup_name=source_backup_name,
        velero_restore_name=velero_name,
        target_namespace=target_namespace,
        target_cluster_id=target_cluster_id,
        mode=mode,
        status="running",
    )
    db.add(restore)
    db.commit()
    db.refresh(restore)
    return restore


# ---------------------------------------------------------------------------
# Credential-based wrappers + background polling (used by the API layer)
# ---------------------------------------------------------------------------

def read_garage_credentials(
    api_url: str, token: str, namespace: Optional[str] = None, db: Optional[Session] = None
) -> Optional[Dict[str, str]]:
    """Read the generated S3 credentials from the ``garage-credentials`` Secret.

    Returns a dict with access_key/secret_key/endpoint/region, or ``None`` if
    the Secret is absent or incomplete (Garage not yet initialised).
    """
    import base64

    if namespace is None:
        namespace = get_default_namespace(db) if db is not None else "platform"

    try:
        v1 = core_api(api_url, token)
        secret = v1.read_namespaced_secret(GARAGE_CREDENTIALS_SECRET, namespace)
    except Exception as exc:  # Secret missing → Garage init not done yet
        logger.info("garage-credentials Secret not readable yet: %s", exc)
        return None

    data = secret.data or {}

    def _dec(key: str) -> Optional[str]:
        raw = data.get(key)
        return base64.b64decode(raw).decode() if raw else None

    access_key = _dec("access_key")
    secret_key = _dec("secret_key")
    if not access_key or not secret_key:
        return None
    return {
        "access_key": access_key,
        "secret_key": secret_key,
        "endpoint": _dec("endpoint") or GARAGE_ENDPOINT,
        "region": _dec("region") or GARAGE_REGION,
    }


def is_s3_ready(api_url: str, token: str, db: Optional[Session] = None) -> tuple[bool, str]:
    """Whether the in-cluster Garage S3 store is usable for backups.

    Ready iff the ``garage-credentials`` Secret is present and complete — it is
    published only after Garage initialises (buckets + access key), so its
    presence is a reliable "object storage is up" signal. Used to gate the
    backup/dump features when Garage is absent or crash-looping.
    """
    try:
        creds = read_garage_credentials(api_url, token, db=db)
    except Exception as exc:  # cluster unreachable, RBAC, etc.
        return False, f"Could not check object storage: {exc}"
    if not creds:
        return False, "S3 storage not ready/installed"
    return True, "S3 storage ready"


def hydrate_target_credentials(
    db: Session,
    target: Optional["models.BackupStorageTarget"],
    api_url: Optional[str] = None,
    token: Optional[str] = None,
) -> Optional["models.BackupStorageTarget"]:
    """Fill a garage target's missing credentials from the cluster Secret.

    No-op when the target already has credentials, is not a garage target, or
    the Secret is unavailable. Lets backups self-heal once Garage is initialised
    without any hard install ordering. Resolves cluster creds from the DB when
    ``api_url``/``token`` are not supplied.
    """
    if target is None or (target.access_key and target.secret_key):
        return target
    if target.type != "garage":
        return target

    if not api_url or not token:
        from app.services import cluster_service

        info = cluster_service.get_current_cluster_info(db)
        if not info:
            return target
        api_url, token = info["api_url"], info["token"]

    creds = read_garage_credentials(api_url, token, db=db)
    if not creds:
        return target

    target.access_key = creds["access_key"]
    target.secret_key = creds["secret_key"]
    target.endpoint = creds["endpoint"] or target.endpoint
    target.region = creds["region"] or target.region
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


def ensure_default_garage_target(
    db: Session, api_url: Optional[str] = None, token: Optional[str] = None
) -> "models.BackupStorageTarget":
    """Create (and credential-hydrate) the default in-cluster Garage target."""
    target = db.query(models.BackupStorageTarget).filter(
        models.BackupStorageTarget.name == "garage-default"
    ).first()
    if not target:
        target = models.BackupStorageTarget(
            name="garage-default", type="garage", endpoint=GARAGE_ENDPOINT,
            bucket=DEFAULT_BUCKET, region=GARAGE_REGION, is_default=True,
        )
        db.add(target)
        db.commit()
        db.refresh(target)
    hydrated = hydrate_target_credentials(db, target, api_url, token)
    return hydrated if hydrated is not None else target


def _poll_backup(backup_id: int, api_url: str, token: str, max_seconds: int = 3600):
    """Background: poll a Backup CR until terminal, updating the DB row."""
    import time

    from app.database import SessionLocal

    db = SessionLocal()
    try:
        api = custom_api(api_url, token)
        deadline = time.time() + max_seconds
        while time.time() < deadline:
            backup = db.query(models.AppBackup).filter(models.AppBackup.id == backup_id).first()
            if not backup:
                return
            sync_backup_status(db, backup, api)
            if backup.status in ("completed", "partial", "failed"):
                return
            time.sleep(5)
    except Exception as exc:
        logger.error("Backup poller error for %s: %s", backup_id, exc, exc_info=True)
    finally:
        db.close()


def _poll_restore(restore_id: int, api_url: str, token: str, max_seconds: int = 3600):
    import time

    from app.database import SessionLocal

    db = SessionLocal()
    try:
        api = custom_api(api_url, token)
        deadline = time.time() + max_seconds
        while time.time() < deadline:
            restore = db.query(models.RestoreJob).filter(models.RestoreJob.id == restore_id).first()
            if not restore:
                return
            sync_restore_status(db, restore, api)
            if restore.status in ("completed", "partial", "failed"):
                return
            time.sleep(5)
    except Exception as exc:
        logger.error("Restore poller error for %s: %s", restore_id, exc, exc_info=True)
    finally:
        db.close()


def start_backup(db: Session, api_url: str, token: str, app_name: str,
                 mode: str = "fs", target_id: Optional[int] = None) -> "models.AppBackup":
    """Create a backup and kick off a background poller."""
    api = custom_api(api_url, token)
    backup = create_backup(db, api, app_name, mode=mode, target_id=target_id)
    _executor.submit(_poll_backup, backup.id, api_url, token)
    return backup


def start_restore(db: Session, api_url: str, token: str, source_backup_name: str,
                  target_namespace: Optional[str] = None, mode: str = "in_place",
                  target_cluster_id: Optional[int] = None) -> "models.RestoreJob":
    api = custom_api(api_url, token)
    restore = create_restore(db, api, source_backup_name, target_namespace=target_namespace,
                             mode=mode, target_cluster_id=target_cluster_id)
    _executor.submit(_poll_restore, restore.id, api_url, token)
    return restore


def delete_backup(db: Session, api_url: str, token: str, backup: "models.AppBackup") -> None:
    """Delete a backup: remove the Velero Backup CR (Velero GCs the S3 objects)
    and the DB row. Imported backups have no live CR, so CR deletion is best-effort."""
    api = custom_api(api_url, token)
    try:
        delete_velero_cr(api, "Backup", backup.velero_backup_name)
    except Exception as exc:
        logger.warning("Could not delete Backup CR %s: %s", backup.velero_backup_name, exc)
    db.delete(backup)
    db.commit()


def velero_installed(api_url: str, token: str) -> bool:
    """True when the Velero CRDs are present (component installed)."""
    api = custom_api(api_url, token)
    try:
        api.list_namespaced_custom_object(
            group=VELERO_GROUP, version=VELERO_VERSION,
            namespace=VELERO_NAMESPACE, plural="backups", limit=1,
        )
        return True
    except Exception:
        return False
