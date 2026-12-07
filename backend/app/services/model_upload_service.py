"""Direct-to-S3 "magic link" model upload for air-gapped inference.

Flow: the browser gets a presigned S3 PUT (or multipart) URL from this service
and uploads the (multi-GB) model file straight to the in-cluster Garage S3
store, never passing the bytes through this backend process. Once the object
lands in S3, an import Job (Kubernetes-native, no DB row) streams it out of S3
into either a shared PVC (mirrors ``huggingface_service``'s per-repo PVC
pattern) or a specific node's hostPath (mirrors the manual air-gapped runbook
flow), then optionally deletes the source object.

No new DB table: Jobs/PVCs discovered via labeled ``kubectl get`` are the
source of truth for the import step, exactly like the HuggingFace-download
precedent. The presign/multipart-upload phase is itself fully stateless on
this backend.

Deliberately reuses ``backup_service``'s Garage/S3 plumbing rather than a
parallel credential system — critically, ``backup_service.ensure_default_garage_target``
is a plain function not gated behind ``BACKUP_FLAG``, so model uploads work
even when the (unrelated) Backups feature is disabled.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import yaml
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.services import backup_service
from app.services.huggingface_service import LABEL_COMPONENT, get_job_logs as _hf_get_job_logs, hf_repo_slug
from app.services.kubectl_runner import run_kubectl as _run_kubectl
from app.services.kubectl_runner import stream_file_to_pod as _stream_file_to_pod
from app.services.gallery_verify import JOB_VERIFY_SOURCE, extract_gallery_import_error
from app.services.model_gallery_names import gallery_model_host_path, validate_gallery_model_name

logger = logging.getLogger(__name__)

# --- Naming / mount conventions ---------------------------------------------

PVC_NAME_PREFIX = "weaverai-upload-"
UPLOAD_PVC_MOUNT_BASE = "/models/uploads"
LOCAL_UPLOAD_HOST_BASE = "/opt/weaverai/uploaded-models"

LABEL_IMPORT_JOB_VALUE = "model-upload-import"
LABEL_UPLOAD_SLUG = "weaverai.io/upload-slug"
LABEL_DESTINATION_KIND = "weaverai.io/destination-kind"
LABEL_GALLERY_MODEL_NAME = "weaverai.io/model-name"

S3_KEY_PREFIX = "model-uploads/"
GALLERY_S3_KEY_PREFIX = "gallery-imports/"
SINGLE_PUT_MAX_BYTES = 5 * 1024**3  # hard S3 single-PUT cap


class _EphemeralS3Target:
    """In-memory S3 target built from PlatformSettings (not BackupStorageTarget)."""

    def __init__(
        self,
        *,
        bucket: str,
        endpoint: str,
        public_endpoint: str,
        region: str,
        access_key: str,
        secret_key: str,
    ) -> None:
        self.id = None
        self.name = "gallery-ephemeral"
        self.type = "external_s3"
        self.bucket = bucket
        self.endpoint = endpoint
        self.public_endpoint = public_endpoint
        self.region = region
        self.access_key = access_key
        self.secret_key = secret_key
        self.is_default = False


# ---------------------------------------------------------------------------
# S3 target / credentials
# ---------------------------------------------------------------------------

def get_s3_target(
    db: Session,
    api_url: str,
    token: str,
    target_id: Optional[int] = None,
) -> "models.BackupStorageTarget":
    """Resolve the storage target to use for a model upload.

    If ``target_id`` is given, look it up explicitly (and hydrate credentials
    if it's a garage target missing them). Otherwise, auto-provision/hydrate
    the default in-cluster Garage target — this is what lets model uploads
    work even with BACKUP_FLAG off, since ``ensure_default_garage_target`` is
    a plain, flag-independent service function.
    """
    if target_id is not None:
        target = backup_service.get_target(db, target_id)
        if target is None:
            raise ValueError(f"Storage target {target_id} not found")
        hydrated = backup_service.hydrate_target_credentials(db, target, api_url, token)
        return hydrated if hydrated is not None else target
    return backup_service.ensure_default_garage_target(db, api_url, token)


def get_gallery_ephemeral_target(db: Session) -> _EphemeralS3Target:
    """Build the gallery ephemeral S3 target from PlatformSettings. Never uses
    weaverai-backups / BackupStorageTarget."""
    from app.services import platform_settings_service as ps

    row = ps.get_or_create_settings(db)
    bucket, endpoint, region, access_key, secret_key = ps.resolve_gallery_ephemeral_creds(db)
    public = (row.gallery_ephemeral_public_endpoint or "").strip() or endpoint
    return _EphemeralS3Target(
        bucket=bucket,
        endpoint=endpoint,
        public_endpoint=public,
        region=region,
        access_key=access_key,
        secret_key=secret_key,
    )


def s3_capabilities(db: Session, api_url: str, token: str) -> Dict[str, Any]:
    """Readiness + available storage targets for the upload UI."""
    from app.services import platform_settings_service as ps

    ready, reason = backup_service.is_s3_ready(api_url, token, db=db)
    if ready:
        # Best-effort: surface the auto-provisioned default target in the list
        # as soon as Garage is up, without requiring an explicit admin action.
        try:
            backup_service.ensure_default_garage_target(db, api_url, token)
        except Exception as exc:
            logger.warning("Could not ensure default garage target: %s", exc)

    targets = db.query(models.BackupStorageTarget).all()
    ephemeral_ok = ps.gallery_ephemeral_configured(db)
    ephemeral_reason = (
        ""
        if ephemeral_ok
        else "Configure Model Gallery ephemeral storage under Management → Platform."
    )
    return {
        "s3_ready": ready,
        "s3_reason": reason,
        "targets": [
            {"id": t.id, "name": t.name, "type": t.type, "is_default": t.is_default}
            for t in targets
        ],
        "direct_archive_enabled": settings.model_upload_direct_archive_enabled,
        "direct_archive_max_bytes": settings.model_upload_direct_archive_max_bytes,
        "ephemeral_s3_configured": ephemeral_ok,
        "ephemeral_s3_reason": ephemeral_reason,
    }


def _s3_client_with_endpoint(target: Any, endpoint_url: str):
    """Like ``backup_service.s3_client`` but with an overridable endpoint —
    used to presign against the browser-facing public endpoint rather than
    the in-cluster address baked into ``target.endpoint``."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=target.region,
        aws_access_key_id=target.access_key,
        aws_secret_access_key=target.secret_key,
        config=Config(s3={"addressing_style": "path"}),
    )


def ensure_bucket_cors(s3_client, bucket: str) -> None:
    """Idempotent CORS setup so the browser can PUT directly and read ETag
    (needed to complete a multipart upload). Best-effort: a failure here
    shouldn't block presigning (older Garage versions may behave oddly)."""
    try:
        s3_client.put_bucket_cors(
            Bucket=bucket,
            CORSConfiguration={
                "CORSRules": [
                    {
                        "AllowedMethods": ["PUT"],
                        "AllowedOrigins": ["*"],
                        "AllowedHeaders": ["*"],
                        "ExposeHeaders": ["ETag"],
                        "MaxAgeSeconds": 3600,
                    }
                ]
            },
        )
    except Exception as exc:
        logger.warning("Could not set bucket CORS on '%s': %s", bucket, exc)


def delete_ephemeral_object(db: Session, *, bucket: str, object_key: str) -> None:
    """Best-effort delete of a gallery ephemeral object. Never raises to callers
    that treat Job success as authoritative for the import."""
    if not bucket or not object_key:
        return
    try:
        target = get_gallery_ephemeral_target(db)
        client = backup_service.s3_client(target)
        client.delete_object(Bucket=bucket, Key=object_key)
    except Exception as exc:
        logger.warning(
            "Could not delete ephemeral gallery object s3://%s/%s: %s",
            bucket,
            object_key,
            exc,
        )


def maybe_delete_operation_object(db: Session, row: Optional[models.ModelImportOperation]) -> None:
    if row is None:
        return
    if row.bucket and row.object_key:
        delete_ephemeral_object(db, bucket=row.bucket, object_key=row.object_key)


# ---------------------------------------------------------------------------
# Presign / multipart lifecycle (browser-facing endpoint)
# ---------------------------------------------------------------------------

def presign_upload(
    db: Session,
    api_url: str,
    token: str,
    *,
    filename: str,
    size_bytes: int,
    target_id: Optional[int] = None,
    destination: Optional[str] = None,
    gallery_model_name: Optional[str] = None,
    target_node: Optional[str] = None,
    created_by: Optional[str] = None,
) -> Dict[str, Any]:
    """Mint a single-PUT or multipart presigned upload for ``filename``.

    When ``destination == "gallery"``, signs against PlatformSettings ephemeral
    S3 (never BackupStorageTarget / weaverai-backups) and creates a
    ModelImportOperation row with bucket/object_key.

    Two clients are used deliberately: ``live_client`` (in-cluster endpoint)
    for calls that actually hit the network from this backend pod
    (``put_bucket_cors``, ``create_multipart_upload``) — the public
    hostname may not be routable from inside the cluster. ``sign_client``
    (public endpoint) is used only for ``generate_presigned_url``.
    """
    is_gallery = (destination or "").strip().lower() == "gallery"
    operation_id: Optional[int] = None

    if is_gallery:
        if not (target_node or "").strip():
            raise ValueError("target_node is required for gallery uploads")
        if not (gallery_model_name or "").strip():
            raise ValueError("gallery_model_name is required for gallery uploads")
        directory_name, _, err = validate_gallery_model_name(gallery_model_name)
        if err or not directory_name:
            raise ValueError(err or "invalid gallery model name")
        target = get_gallery_ephemeral_target(db)
        live_endpoint = target.endpoint
        sign_endpoint = target.public_endpoint or target.endpoint
        key_prefix = GALLERY_S3_KEY_PREFIX
    else:
        target = get_s3_target(db, api_url, token, target_id=target_id)
        if not target.access_key or not target.secret_key:
            raise ValueError("Storage target has no credentials configured yet")
        live_endpoint = target.endpoint
        sign_endpoint = backup_service.resolve_public_endpoint(db, target)
        key_prefix = S3_KEY_PREFIX
        directory_name = None

    if not target.access_key or not target.secret_key:
        raise ValueError("Storage target has no credentials configured yet")

    dev_ep = (settings.model_upload_dev_s3_endpoint or "").strip()
    if dev_ep:
        live_client = _s3_client_with_endpoint(target, dev_ep)
        sign_client = live_client
    else:
        live_client = _s3_client_with_endpoint(target, live_endpoint)
        sign_client = _s3_client_with_endpoint(target, sign_endpoint)
    ensure_bucket_cors(live_client, target.bucket)

    object_key = f"{key_prefix}{uuid4().hex}/{filename}"
    ttl = settings.model_upload_url_ttl_seconds

    if is_gallery and directory_name:
        from app.services import model_import_operations as ops_svc

        op = ops_svc.create_operation(
            db,
            target_node=(target_node or "").strip(),
            gallery_model_name=directory_name,
            filename=filename,
            size_bytes=size_bytes,
            created_by=created_by,
            phase="uploading",
            status="running",
            bucket=target.bucket,
            object_key=object_key,
        )
        operation_id = op.id

    if size_bytes <= SINGLE_PUT_MAX_BYTES:
        url = sign_client.generate_presigned_url(
            "put_object",
            Params={"Bucket": target.bucket, "Key": object_key},
            ExpiresIn=ttl,
        )
        return {
            "mode": "single",
            "bucket": target.bucket,
            "object_key": object_key,
            "target_id": getattr(target, "id", None),
            "operation_id": operation_id,
            "url": url,
            "expires_in_seconds": ttl,
        }

    part_size_bytes = settings.model_upload_part_size_mb * 1024 * 1024
    part_count = math.ceil(size_bytes / part_size_bytes)

    created = live_client.create_multipart_upload(Bucket=target.bucket, Key=object_key)
    upload_id = created["UploadId"]

    parts: List[Dict[str, Any]] = []
    for part_number in range(1, part_count + 1):
        part_url = sign_client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": target.bucket,
                "Key": object_key,
                "PartNumber": part_number,
                "UploadId": upload_id,
            },
            ExpiresIn=ttl,
        )
        parts.append({"part_number": part_number, "url": part_url})

    return {
        "mode": "multipart",
        "bucket": target.bucket,
        "object_key": object_key,
        "target_id": getattr(target, "id", None),
        "operation_id": operation_id,
        "upload_id": upload_id,
        "parts": parts,
        "part_size_bytes": part_size_bytes,
        "expires_in_seconds": ttl,
    }


def complete_multipart(
    db: Session,
    api_url: str,
    token: str,
    *,
    target_id: Optional[int],
    bucket: str,
    object_key: str,
    upload_id: str,
    parts: List[Dict[str, Any]],
    destination: Optional[str] = None,
) -> Tuple[bool, str]:
    if (destination or "").strip().lower() == "gallery":
        target = get_gallery_ephemeral_target(db)
    else:
        target = get_s3_target(db, api_url, token, target_id=target_id)
    client = backup_service.s3_client(target)
    try:
        client.complete_multipart_upload(
            Bucket=bucket,
            Key=object_key,
            UploadId=upload_id,
            MultipartUpload={
                "Parts": [
                    {"ETag": p["etag"], "PartNumber": p["part_number"]} for p in parts
                ]
            },
        )
    except Exception as exc:
        return False, str(exc)
    return True, "Multipart upload completed"


def abort_multipart(
    db: Session,
    api_url: str,
    token: str,
    *,
    target_id: Optional[int],
    bucket: str,
    object_key: str,
    upload_id: str,
    destination: Optional[str] = None,
) -> Tuple[bool, str]:
    if (destination or "").strip().lower() == "gallery":
        target = get_gallery_ephemeral_target(db)
    else:
        target = get_s3_target(db, api_url, token, target_id=target_id)
    client = backup_service.s3_client(target)
    try:
        client.abort_multipart_upload(Bucket=bucket, Key=object_key, UploadId=upload_id)
    except Exception as exc:
        return False, str(exc)
    return True, "Multipart upload aborted"


# ---------------------------------------------------------------------------
# Import Job (S3 -> PVC / hostPath), in-cluster endpoint
# ---------------------------------------------------------------------------

# Shared preamble: air-gapped by default — never pip install at Job runtime.
# Use an image with boto3 already installed (Management → Platform → Image),
# or paste a custom import script under Gallery import Job → Import script.
_ENSURE_BOTO3_BASH = r"""
if ! python -c "import boto3" >/dev/null 2>&1; then
  echo "ERROR: boto3 is not installed in this Job image." >&2
  echo "Air-gapped clusters cannot pip install at runtime." >&2
  echo "Set Management → Platform → Gallery import Job → Image to an image that" >&2
  echo "includes boto3 (e.g. python:3.11-slim + boto3), pull policy Never," >&2
  echo "or provide a custom Import script that does not need boto3/pip." >&2
  exit 1
fi
"""

_IMPORT_BASH_SCRIPT = r"""set -euo pipefail
""" + _ENSURE_BOTO3_BASH + r"""
python -u <<'PY'
import boto3, os, tarfile, shutil
from botocore.config import Config
s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name=os.environ["S3_REGION"],
                   aws_access_key_id=os.environ["S3_ACCESS_KEY"], aws_secret_access_key=os.environ["S3_SECRET_KEY"],
                   config=Config(s3={"addressing_style": "path"}))
bucket, key, dest, fname = os.environ["S3_BUCKET"], os.environ["S3_KEY"], os.environ["DEST_DIR"], os.environ["ORIG_FILENAME"]
os.makedirs(dest, exist_ok=True)
obj = s3.get_object(Bucket=bucket, Key=key)
body = obj["Body"]
if fname.endswith((".tar.gz", ".tgz", ".tar")):
    mode = "r|gz" if fname.endswith((".tar.gz", ".tgz")) else "r|"
    with tarfile.open(fileobj=body, mode=mode) as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:
            tf.extractall(dest)  # python<3.12 without extraction-filter support
else:
    with open(os.path.join(dest, fname), "wb") as f:
        shutil.copyfileobj(body, f)
os.system(f"chown -R {os.environ['CHOWN_UID']}:{os.environ['CHOWN_GID']} " + dest)
if os.environ.get("DELETE_SOURCE") == "1":
    s3.delete_object(Bucket=bucket, Key=key)
print("import complete")
PY
"""

_GALLERY_IMPORT_BASH_SCRIPT = r"""set -euo pipefail
echo "gallery import: starting (boto3 check)" >&2
""" + _ENSURE_BOTO3_BASH + r"""
python -u <<'PY'
import boto3, os, tarfile, zipfile, shutil, sys, uuid, json, struct
from pathlib import Path
from botocore.config import Config

WEIGHT_NAMES = {"pytorch_model.bin", "model.bin", "model.safetensors", "consolidated.safetensors"}

def emit_phase(name: str) -> None:
    print(f"WEAVERAI_PHASE={name}", flush=True)

def emit_progress(pct: int) -> None:
    print(f"WEAVERAI_PROGRESS={max(0, min(100, int(pct)))}", flush=True)

def log(msg: str) -> None:
    print(msg, flush=True)

def map_progress(lo: int, hi: int, done: int, total: int) -> int:
    if total <= 0:
        return lo
    frac = min(1.0, max(0.0, float(done) / float(total)))
    return int(lo + (hi - lo) * frac)

def validate_tar_members(tf, dest: Path):
    dest = dest.resolve()
    members = tf.getmembers()
    for member in members:
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(dest) + os.sep) and target != dest:
            raise ValueError(f"unsafe tar path: {member.name}")
        if member.isdev():
            raise ValueError(f"special device entry: {member.name}")
        if member.issym() or member.islnk():
            raise ValueError(f"symlink/hardlink not allowed: {member.name}")
    return members

def extract_tar_with_progress(tf, dest: Path, *, lo: int, hi: int):
    members = validate_tar_members(tf, dest)
    total = max(1, len(members))
    last_pct = -1
    for i, member in enumerate(members, start=1):
        try:
            tf.extract(member, dest, filter="data")
        except TypeError:
            tf.extract(member, dest)
        pct = map_progress(lo, hi, i, total)
        if pct != last_pct and (pct == hi or pct - last_pct >= 2 or i == total):
            emit_progress(pct)
            last_pct = pct
            if i == 1 or i == total or i % 25 == 0:
                log(f"extract: {i}/{total} entries ({pct}%)")

def extract_zip_with_progress(zf, dest: Path, *, lo: int, hi: int):
    dest = dest.resolve()
    names = zf.namelist()
    for name in names:
        if name.startswith("/") or ".." in Path(name).parts:
            raise ValueError(f"unsafe zip path: {name}")
        target = (dest / name).resolve()
        if not str(target).startswith(str(dest) + os.sep) and target != dest:
            raise ValueError(f"unsafe zip path: {name}")
    total = max(1, len(names))
    last_pct = -1
    for i, name in enumerate(names, start=1):
        zf.extract(name, dest)
        pct = map_progress(lo, hi, i, total)
        if pct != last_pct and (pct == hi or pct - last_pct >= 2 or i == total):
            emit_progress(pct)
            last_pct = pct
            if i == 1 or i == total or i % 25 == 0:
                log(f"extract: {i}/{total} entries ({pct}%)")

def find_model_root(staging: Path) -> Path:
    if (staging / "config.json").is_file():
        return staging
    subdirs = [p for p in staging.iterdir() if p.is_dir() and not p.name.startswith(".")]
    if len(subdirs) == 1 and (subdirs[0] / "config.json").is_file():
        return subdirs[0]
    raise ValueError("archive must contain config.json at root or in a single subdirectory")
""" + JOB_VERIFY_SOURCE + r"""
gallery_base = Path(os.environ["GALLERY_BASE"])
staging = Path(os.environ["STAGING_DIR"])
final_dir = Path(os.environ["FINAL_DIR"])
staging.mkdir(parents=True, exist_ok=True)

if final_dir.exists() and (final_dir / "config.json").is_file():
    raise ValueError(f"model already exists at {final_dir}")

emit_phase("extracting")
emit_progress(0)
log(f"download: fetching s3://{os.environ['S3_BUCKET']}/{os.environ['S3_KEY']}")

s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name=os.environ["S3_REGION"],
                   aws_access_key_id=os.environ["S3_ACCESS_KEY"], aws_secret_access_key=os.environ["S3_SECRET_KEY"],
                   config=Config(s3={"addressing_style": "path"}))
bucket, key, fname = os.environ["S3_BUCKET"], os.environ["S3_KEY"], os.environ["ORIG_FILENAME"]
obj = s3.get_object(Bucket=bucket, Key=key)
body = obj["Body"]
total_size = int(obj.get("ContentLength") or 0)
archive_path = staging / fname
downloaded = 0
last_pct = -1
chunk = 8 * 1024 * 1024
with open(archive_path, "wb") as f:
    while True:
        data = body.read(chunk)
        if not data:
            break
        f.write(data)
        downloaded += len(data)
        if total_size > 0:
            pct = map_progress(0, 45, downloaded, total_size)
            if pct != last_pct and (pct == 45 or pct - last_pct >= 2):
                emit_progress(pct)
                last_pct = pct
                log(f"download: {downloaded}/{total_size} bytes ({pct}%)")
        elif downloaded and downloaded % (64 * 1024 * 1024) < chunk:
            log(f"download: {downloaded} bytes")
emit_progress(45)
log(f"download complete: {downloaded} bytes -> {archive_path}")

log(f"extract: unpacking {fname}")
if fname.endswith((".tar.gz", ".tgz")):
    with tarfile.open(archive_path, "r:gz") as tf:
        extract_tar_with_progress(tf, staging, lo=45, hi=80)
elif fname.endswith(".tar"):
    with tarfile.open(archive_path, "r:") as tf:
        extract_tar_with_progress(tf, staging, lo=45, hi=80)
elif fname.endswith(".zip"):
    with zipfile.ZipFile(archive_path) as zf:
        extract_zip_with_progress(zf, staging, lo=45, hi=80)
else:
    raise ValueError("gallery import requires .tar.gz, .tgz, .tar, or .zip")
emit_progress(80)
log("extract complete")

emit_phase("verifying")
emit_progress(85)
log("verify: checking model layout and weights")
model_root = find_model_root(staging)
report = verify_model_directory(model_root)
if report.get("status") == "rejected":
    raise ValueError(format_verification_errors(report.get("errors") or ["verification failed"]))
emit_progress(92)
log("verify complete")

emit_phase("finalizing")
emit_progress(95)
log(f"finalize: moving model to {final_dir}")
final_dir.parent.mkdir(parents=True, exist_ok=True)
if final_dir.exists():
    shutil.rmtree(final_dir)
shutil.move(str(model_root), str(final_dir))
shutil.rmtree(staging, ignore_errors=True)
os.system(f"chmod -R a+rX {final_dir}")
if os.environ.get("DELETE_SOURCE") == "1":
    s3.delete_object(Bucket=bucket, Key=key)
    log("finalize: deleted ephemeral S3 object")
emit_progress(100)
log("gallery import complete")
PY
"""


def get_default_gallery_import_script() -> str:
    """Built-in air-gap-safe gallery import Job script (no runtime pip)."""
    return _GALLERY_IMPORT_BASH_SCRIPT


_GALLERY_DIRECT_IMPORT_BASH_SCRIPT = r"""set -euo pipefail
python -u <<'PY'
import os, tarfile, zipfile, shutil, time, json, struct
from pathlib import Path

WEIGHT_NAMES = {"pytorch_model.bin", "model.bin", "model.safetensors", "consolidated.safetensors"}

def safe_extract_tar(tf, dest: Path):
    dest = dest.resolve()
    members = tf.getmembers()
    for member in members:
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(dest) + os.sep) and target != dest:
            raise ValueError(f"unsafe tar path: {member.name}")
        if member.isdev():
            raise ValueError(f"special device entry: {member.name}")
        if member.issym() or member.islnk():
            raise ValueError(f"symlink/hardlink not allowed: {member.name}")
    total = sum(int(m.size or 0) for m in members if m.isfile()) or 1
    done = 0
    last_pct = -1
    for member in members:
        try:
            tf.extract(member, dest, filter="data")
        except TypeError:
            tf.extract(member, dest)
        if member.isfile():
            done += int(member.size or 0)
            pct = min(99, int(100 * done / total))
            if pct != last_pct and (pct == 0 or pct == 99 or pct - last_pct >= 2):
                print(f"WEAVERAI_PROGRESS={pct}", flush=True)
                last_pct = pct
    print("WEAVERAI_PROGRESS=100", flush=True)

def safe_extract_zip(zf, dest: Path):
    dest = dest.resolve()
    names = zf.namelist()
    for name in names:
        if name.startswith("/") or ".." in Path(name).parts:
            raise ValueError(f"unsafe zip path: {name}")
        target = (dest / name).resolve()
        if not str(target).startswith(str(dest) + os.sep) and target != dest:
            raise ValueError(f"unsafe zip path: {name}")
    infos = zf.infolist()
    total = sum(int(i.file_size or 0) for i in infos if not i.is_dir()) or 1
    done = 0
    last_pct = -1
    for info in infos:
        zf.extract(info, dest)
        if not info.is_dir():
            done += int(info.file_size or 0)
            pct = min(99, int(100 * done / total))
            if pct != last_pct and (pct == 0 or pct == 99 or pct - last_pct >= 2):
                print(f"WEAVERAI_PROGRESS={pct}", flush=True)
                last_pct = pct
    print("WEAVERAI_PROGRESS=100", flush=True)

def find_model_root(staging: Path) -> Path:
    if (staging / "config.json").is_file():
        return staging
    subdirs = [p for p in staging.iterdir() if p.is_dir() and not p.name.startswith(".")]
    if len(subdirs) == 1 and (subdirs[0] / "config.json").is_file():
        return subdirs[0]
    raise ValueError("archive must contain config.json at root or in a single subdirectory")
""" + JOB_VERIFY_SOURCE + r"""
archive_path = Path(os.environ["ARCHIVE_PATH"])
orig_name = os.environ.get("ORIG_FILENAME", archive_path.name)
for _ in range(600):
    if archive_path.is_file() and archive_path.stat().st_size > 0:
        break
    time.sleep(1)
else:
    raise ValueError("archive not received in time")

staging = Path(os.environ["STAGING_DIR"])
final_dir = Path(os.environ["FINAL_DIR"])
staging.mkdir(parents=True, exist_ok=True)

if final_dir.exists() and (final_dir / "config.json").is_file():
    raise ValueError(f"model already exists at {final_dir}")

print("WEAVERAI_PHASE=extracting", flush=True)
fname = orig_name.lower()
if fname.endswith((".tar.gz", ".tgz")):
    with tarfile.open(archive_path, "r:gz") as tf:
        safe_extract_tar(tf, staging)
elif fname.endswith(".tar"):
    with tarfile.open(archive_path, "r:") as tf:
        safe_extract_tar(tf, staging)
elif fname.endswith(".zip"):
    with zipfile.ZipFile(archive_path) as zf:
        safe_extract_zip(zf, staging)
else:
    raise ValueError("gallery import requires .tar.gz, .tgz, .tar, or .zip")

print("WEAVERAI_PHASE=verifying", flush=True)
model_root = find_model_root(staging)
report = verify_model_directory(model_root)
if report.get("status") == "rejected":
    raise ValueError(format_verification_errors(report.get("errors") or ["verification failed"]))
print("WEAVERAI_PHASE=finalizing", flush=True)
final_dir.parent.mkdir(parents=True, exist_ok=True)
if final_dir.exists():
    shutil.rmtree(final_dir)
shutil.move(str(model_root), str(final_dir))
shutil.rmtree(staging, ignore_errors=True)
archive_path.unlink(missing_ok=True)
os.system(f"chmod -R a+rX {final_dir}")
print("gallery direct import complete")
PY
"""


def _is_gallery_archive_filename(filename: str) -> bool:
    name = (filename or "").lower().strip()
    return name.endswith((".tar.gz", ".tgz", ".tar", ".zip"))


def explain_archive_transfer_error(raw: str, archive_bytes: int = 0) -> str:
    """Translate kubectl/websocket copy failures into a customer-facing message.

    The raw output is klog noise (``websocket.go``, ``i/o timeout``,
    ``next reader``) that means nothing to an operator uploading a model.
    """
    text = (raw or "").strip()
    lower = text.lower()
    size_hint = ""
    if archive_bytes > 0:
        size_hint = f" (archive is {archive_bytes / 1024 ** 3:.1f} GiB)"

    if "no space left on device" in lower:
        return (
            "The node ran out of disk space while receiving the archive"
            f"{size_hint}. Free space under the gallery models path, or remove "
            "unused models from the Model Gallery, then upload again."
        )
    if "command timed out" in lower:
        return (
            "The upload to the node timed out"
            f"{size_hint}. Large archives over a slow link can exceed the import "
            "timeout. Retry, or raise MODEL_UPLOAD_DIRECT_ARCHIVE_TIMEOUT_SECONDS."
        )
    if any(
        marker in lower
        for marker in (
            "i/o timeout",
            "error reading from error stream",
            "next reader",
            "websocket",
            "broken pipe",
            "connection reset",
            "unexpected eof",
        )
    ):
        return (
            "The connection to the Kubernetes API dropped while streaming the "
            f"archive to the node{size_hint}, so the import was cancelled and "
            "nothing was staged. This is a network/API-server timeout, not a "
            "problem with your model. Retry the upload; if it keeps failing, "
            "check that the cluster API is reachable and stable from the "
            "platform, or copy the archive onto the node manually."
        )
    if "unable to upgrade connection" in lower or "connection refused" in lower:
        return (
            "The platform could not open an exec stream to the import pod "
            "(the cluster API refused the connection). Verify the cluster is "
            "reachable and the API server allows pod exec, then retry."
        )
    if "not found" in lower and "pod" in lower:
        return (
            "The import pod disappeared before the archive finished uploading. "
            "Retry the upload, and check node capacity/evictions if it repeats."
        )
    if not text:
        return "Could not copy the archive to the import pod on the node."
    return extract_gallery_import_error(text)


# Container waiting reasons that will never resolve on their own — fail the
# upload immediately instead of making the user watch a silent progress bar.
_FATAL_WAITING_REASONS = {
    "ErrImagePull": "the import image could not be pulled",
    "ImagePullBackOff": "the import image could not be pulled",
    "InvalidImageName": "the import image name is invalid",
    "CreateContainerConfigError": "the import container config is invalid",
    "CreateContainerError": "the import container could not be created",
    "CrashLoopBackOff": "the import container keeps crashing",
}


def _pod_startup_problem(pod: Dict[str, Any]) -> Optional[str]:
    """Return a human reason when an import pod can never reach Running."""
    status = pod.get("status") or {}
    phase = status.get("phase")

    for cond in status.get("conditions") or []:
        if cond.get("reason") == "Unschedulable":
            return (
                "the import pod could not be scheduled on the target node "
                f"({cond.get('message') or 'no matching node'})"
            )

    for cs in status.get("containerStatuses") or []:
        waiting = (cs.get("state") or {}).get("waiting") or {}
        reason = waiting.get("reason")
        if reason in _FATAL_WAITING_REASONS:
            detail = (waiting.get("message") or "").strip()
            base = _FATAL_WAITING_REASONS[reason]
            return f"{base} ({detail})" if detail else base

    if phase == "Failed":
        return status.get("message") or "the import pod failed to start"
    return None


def _wait_for_job_pod(
    job_name: str,
    namespace: str,
    api_url: str,
    token: str,
    *,
    timeout_seconds: int = 180,
) -> Tuple[bool, str]:
    deadline = time.time() + timeout_seconds
    last_problem: Optional[str] = None
    while time.time() < deadline:
        ok, out = _run_kubectl(
            [
                "get", "pods", "-n", namespace,
                "-l", f"job-name={job_name}",
                "-o", "json",
            ],
            api_url,
            token,
            timeout=30,
        )
        if ok and out.strip():
            try:
                items = (json.loads(out).get("items") or [])
            except json.JSONDecodeError:
                items = []
            for pod in items:
                phase = (pod.get("status") or {}).get("phase")
                pod_name = (pod.get("metadata") or {}).get("name") or ""
                if phase == "Running" and pod_name:
                    return True, pod_name
                problem = _pod_startup_problem(pod)
                if problem:
                    last_problem = problem
            if last_problem:
                return False, (
                    f"The upload could not start because {last_problem}. "
                    "Nothing was staged on the node."
                )
        time.sleep(2)
    return False, (
        "The import pod never started on the target node "
        f"(waited {timeout_seconds}s). Check node capacity and that the import "
        "image is available on the node, then retry."
    )


_PHASE_RE = re.compile(r"WEAVERAI_PHASE=(extracting|verifying|finalizing)")
_PROGRESS_RE = re.compile(r"WEAVERAI_PROGRESS=(\d{1,3})")
IMPORT_PHASES = ("queued", "uploading", "extracting", "verifying", "finalizing")


def last_import_phase(text: str) -> Optional[str]:
    found = None
    for match in _PHASE_RE.finditer(text or ""):
        found = match.group(1)
    return found


def last_import_progress(text: str) -> Optional[int]:
    found = None
    for match in _PROGRESS_RE.finditer(text or ""):
        try:
            found = max(0, min(100, int(match.group(1))))
        except (TypeError, ValueError):
            continue
    return found


def _wait_for_job_terminal(
    job_name: str,
    namespace: str,
    api_url: str,
    token: str,
    *,
    timeout_seconds: int = 900,
    on_phase: Optional[Any] = None,
    on_progress: Optional[Any] = None,
) -> Tuple[bool, str]:
    deadline = time.time() + timeout_seconds
    last_phase: Optional[str] = None
    last_progress: Optional[int] = None
    while time.time() < deadline:
        ok, out = _run_kubectl(
            ["get", "job", job_name, "-n", namespace, "-o", "json"],
            api_url,
            token,
            timeout=30,
        )
        if ok:
            try:
                status = json.loads(out).get("status") or {}
            except json.JSONDecodeError:
                status = {}
            logs_ok, logs = get_import_job_logs(
                job_name, namespace, api_url, token, tail_lines=200,
            )
            log_text = logs if logs_ok else ""
            phase = last_import_phase(log_text)
            if phase and phase != last_phase:
                last_phase = phase
                if on_phase:
                    on_phase(phase)
            progress = last_import_progress(log_text)
            if progress is not None and progress != last_progress:
                last_progress = progress
                if on_progress:
                    on_progress(progress)
            failed = int(status.get("failed") or 0)
            succeeded = int(status.get("succeeded") or 0)
            if failed > 0:
                return False, extract_gallery_import_error(log_text)
            if succeeded > 0:
                if on_progress:
                    on_progress(100)
                return True, "Succeeded"
        time.sleep(2)
    return False, f"Timed out waiting for import job '{job_name}'"


def start_gallery_direct_archive_import(
    *,
    local_archive_path: str,
    filename: str,
    name: str,
    namespace: str,
    target_node: str,
    api_url: str,
    token: str,
    db: Optional[Session] = None,
    operation_id: Optional[int] = None,
    wait_for_completion: bool = True,
) -> Tuple[bool, str, Optional[str], Dict[str, Any]]:
    """Create the gallery import Job (and optionally stream + wait until done).

    When ``wait_for_completion`` is False the Job is created and this returns
    immediately so the HTTP handler can respond 202; call
    ``continue_gallery_direct_archive_import`` in a background thread to stream
    the archive into the Job and finalize the operation.
    """
    def _fail(msg: str, job: Optional[str] = None) -> Tuple[bool, str, Optional[str], Dict[str, Any]]:
        if db is not None and operation_id is not None:
            from app.services.model_import_operations import finalize_operation
            finalize_operation(db, operation_id, status="failed", error=msg)
        return False, msg, job, {}

    if not settings.model_upload_direct_archive_enabled:
        return _fail("Direct archive upload is disabled")

    if not _is_gallery_archive_filename(filename):
        return _fail("Gallery import requires .tar.gz, .tgz, .tar, or .zip")

    try:
        size_bytes = os.path.getsize(local_archive_path)
    except OSError as exc:
        return _fail(f"Could not read archive: {exc}")

    max_bytes = settings.model_upload_direct_archive_max_bytes
    if size_bytes <= 0:
        return _fail("Archive file is empty")
    if size_bytes > max_bytes:
        return _fail(f"Archive exceeds direct upload limit ({max_bytes} bytes)")

    directory_name, _, err = validate_gallery_model_name(name)
    if err or not directory_name:
        return _fail(err or "invalid gallery model name")

    if not (target_node or "").strip():
        return _fail("target_node is required for gallery destination")

    gallery_base = (settings.gallery_models_base_path or "/srv/weaver/models").rstrip("/")
    staging_dir = f"{gallery_base}/.imports/{uuid4().hex}"
    try:
        final_dir = gallery_model_host_path(gallery_base, directory_name)
    except ValueError as exc:
        return _fail(str(exc))

    job_name = f"gallery-import-{directory_name}-{int(time.time())}"[:63].strip("-")
    archive_in_pod = "/staging/incoming.archive"
    dest_info: Dict[str, Any] = {
        "target_node": target_node,
        "host_path": final_dir,
        "staging_path": staging_dir,
        "gallery_model_name": directory_name,
        "archive_in_pod": archive_in_pod,
        "size_bytes": size_bytes,
    }

    env = [
        {"name": "GALLERY_BASE", "value": gallery_base},
        {"name": "STAGING_DIR", "value": staging_dir},
        {"name": "FINAL_DIR", "value": final_dir},
        {"name": "ARCHIVE_PATH", "value": archive_in_pod},
        {"name": "ORIG_FILENAME", "value": filename},
        {"name": "MODEL_NAME", "value": directory_name},
    ]

    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": job_name,
            "namespace": namespace,
            "labels": {
                LABEL_COMPONENT: LABEL_IMPORT_JOB_VALUE,
                LABEL_UPLOAD_SLUG: directory_name[:63],
                LABEL_DESTINATION_KIND: "gallery",
                LABEL_GALLERY_MODEL_NAME: directory_name[:63],
            },
        },
        "spec": {
            "ttlSecondsAfterFinished": 86400,
            "backoffLimit": 0,
            "template": {
                "metadata": {"labels": {LABEL_COMPONENT: LABEL_IMPORT_JOB_VALUE}},
                "spec": {
                    "restartPolicy": "Never",
                    "nodeName": target_node,
                    "containers": [
                        {
                            "name": "import",
                            "image": settings.model_import_image,
                            "imagePullPolicy": "IfNotPresent",
                            "command": ["/bin/bash", "-c"],
                            "args": [_GALLERY_DIRECT_IMPORT_BASH_SCRIPT],
                            "env": env,
                            "volumeMounts": [
                                {"name": "staging", "mountPath": "/staging"},
                                {"name": "models", "mountPath": gallery_base},
                            ],
                        }
                    ],
                    "volumes": [
                        {"name": "staging", "emptyDir": {}},
                        {
                            "name": "models",
                            "hostPath": {"path": gallery_base, "type": "DirectoryOrCreate"},
                        },
                    ],
                },
            },
        },
    }

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        api_url,
        token,
        stdin_data=yaml.dump(job),
    )
    if not ok:
        if db is not None and operation_id is not None:
            from app.services.model_import_operations import finalize_operation
            finalize_operation(
                db, operation_id, status="failed",
                error=out or "failed to create direct import job",
            )
        return False, out or "failed to create direct import job", None, dest_info

    if db is not None and operation_id is not None:
        from app.services.model_import_operations import update_operation
        update_operation(db, operation_id, job_name=job_name, phase="uploading")

    if not wait_for_completion:
        return (
            True,
            f"Import job {job_name} accepted; staging continues on the node",
            job_name,
            dest_info,
        )

    cont_ok, cont_msg = continue_gallery_direct_archive_import(
        local_archive_path=local_archive_path,
        job_name=job_name,
        namespace=namespace,
        api_url=api_url,
        token=token,
        size_bytes=size_bytes,
        archive_in_pod=archive_in_pod,
        final_dir=final_dir,
        operation_id=operation_id,
        delete_local_archive=False,
    )
    if not cont_ok:
        return False, cont_msg, job_name, dest_info
    return True, cont_msg, job_name, dest_info


def continue_gallery_direct_archive_import(
    *,
    local_archive_path: str,
    job_name: str,
    namespace: str,
    api_url: str,
    token: str,
    size_bytes: int,
    archive_in_pod: str = "/staging/incoming.archive",
    final_dir: str = "",
    operation_id: Optional[int] = None,
    delete_local_archive: bool = True,
) -> Tuple[bool, str]:
    """Stream archive into the import Job pod and wait until the Job finishes.

    Opens its own DB session when ``operation_id`` is set so it is safe to run
    from a background thread after the request session is closed.
    """
    from app.database import SessionLocal
    from app.services import model_import_operations as ops_svc

    db: Optional[Session] = None
    try:
        if operation_id is not None:
            db = SessionLocal()

        def _update(**kwargs: Any) -> None:
            if db is None or operation_id is None:
                return
            ops_svc.update_operation(db, operation_id, **kwargs)

        def _finalize(status: str, error: Optional[str] = None, phase: Optional[str] = None) -> None:
            if db is None or operation_id is None:
                return
            ops_svc.finalize_operation(
                db, operation_id, status=status, error=error, phase=phase,
            )

        pod_ok, pod_ref = _wait_for_job_pod(job_name, namespace, api_url, token)
        if not pod_ok:
            _finalize("failed", error=pod_ref)
            return False, pod_ref

        pod_name = pod_ref
        import_timeout = settings.model_upload_direct_archive_timeout_seconds
        _update(phase="uploading")
        cp_ok, cp_out = _stream_file_to_pod(
            local_archive_path,
            namespace,
            pod_name,
            archive_in_pod,
            api_url,
            token,
            timeout=import_timeout,
        )
        if not cp_ok:
            stop_import_job(job_name, namespace, api_url, token)
            logger.warning(
                "Gallery archive transfer failed for job %s: %s", job_name, cp_out,
            )
            err = explain_archive_transfer_error(cp_out, size_bytes)
            _finalize("failed", error=err)
            return False, err

        _update(phase="extracting")

        def _on_phase(phase: str) -> None:
            _update(phase=phase)

        def _on_progress(pct: int) -> None:
            _update(progress_percent=pct)

        done_ok, done_msg = _wait_for_job_terminal(
            job_name, namespace, api_url, token,
            timeout_seconds=import_timeout,
            on_phase=_on_phase,
            on_progress=_on_progress,
        )
        if not done_ok:
            _finalize("failed", error=done_msg)
            return False, done_msg

        dest = final_dir or job_name
        _finalize("completed", phase="finalizing")
        return True, f"Gallery model imported to {dest}"
    except Exception as exc:
        logger.exception(
            "Background gallery import failed for job %s", job_name,
        )
        if db is not None and operation_id is not None:
            try:
                ops_svc.finalize_operation(
                    db, operation_id, status="failed", error=str(exc),
                )
            except Exception:
                logger.exception(
                    "Could not finalize failed operation %s", operation_id,
                )
        return False, str(exc)
    finally:
        if db is not None:
            db.close()
        if delete_local_archive and local_archive_path and os.path.exists(local_archive_path):
            try:
                os.unlink(local_archive_path)
            except OSError:
                logger.warning("Could not delete temp archive %s", local_archive_path)


def sync_live_operations_from_jobs(
    db: Session,
    api_url: str,
    token: str,
) -> None:
    """Reconcile running operations with Kubernetes Job status (extract durability).

    If the API process dies after the archive was streamed, the Job still runs;
    listing operations picks up completion/failure from Job + logs.
    """
    from app.services import model_import_operations as ops_svc

    for row in list(ops_svc.list_live(db)):
        if row.status not in ("queued", "running") or not row.job_name:
            continue
        ok, out = _run_kubectl(
            ["get", "job", row.job_name, "-n", row.namespace, "-o", "json"],
            api_url,
            token,
            timeout=30,
        )
        if not ok:
            continue
        try:
            status = json.loads(out).get("status") or {}
        except json.JSONDecodeError:
            continue
        logs_ok, logs = get_import_job_logs(
            row.job_name, row.namespace, api_url, token, tail_lines=200,
        )
        log_text = logs if logs_ok else ""
        phase = last_import_phase(log_text)
        progress = last_import_progress(log_text)
        updates: Dict[str, Any] = {}
        if phase and phase != row.phase:
            updates["phase"] = phase
        if progress is not None and progress != row.progress_percent:
            updates["progress_percent"] = progress
        if updates:
            ops_svc.update_operation(db, row.id, **updates)

        failed = int(status.get("failed") or 0)
        succeeded = int(status.get("succeeded") or 0)
        if failed > 0:
            ops_svc.finalize_operation(
                db,
                row.id,
                status="failed",
                error=extract_gallery_import_error(log_text),
            )
        elif succeeded > 0:
            # Job success is authoritative for the import. Best-effort delete
            # of the ephemeral object must not flip the operation to failed.
            maybe_delete_operation_object(db, row)
            ops_svc.finalize_operation(
                db, row.id, status="completed", phase="finalizing",
            )


def _default_storage_class() -> Optional[str]:
    sc = (settings.weaverai_shared_models_storage_class or "").strip()
    return sc or None


def _upload_pvc_name(slug: str) -> str:
    return f"{PVC_NAME_PREFIX}{slug}"[:63]


def generate_upload_pvc_manifest(
    *,
    name: str,
    namespace: str,
    slug: str,
    storage_size: str,
    storage_class_name: Optional[str] = None,
) -> dict:
    spec: Dict[str, Any] = {
        "accessModes": ["ReadWriteOnce"],
        "volumeMode": "Filesystem",
        "resources": {"requests": {"storage": storage_size}},
    }
    sc = (storage_class_name or "").strip() or _default_storage_class()
    if sc:
        spec["storageClassName"] = sc
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                LABEL_COMPONENT: LABEL_IMPORT_JOB_VALUE,
                LABEL_UPLOAD_SLUG: slug[:63],
            },
        },
        "spec": spec,
    }


def apply_upload_pvc(
    *,
    slug: str,
    namespace: str,
    storage_size: str,
    cluster_api_url: str,
    cluster_token: str,
    storage_class_name: Optional[str] = None,
) -> Tuple[bool, str, str]:
    """Idempotent apply of the per-upload PVC. Returns (ok, message, pvc_name)."""
    pvc_name = _upload_pvc_name(slug)
    manifest = generate_upload_pvc_manifest(
        name=pvc_name,
        namespace=namespace,
        slug=slug,
        storage_size=storage_size,
        storage_class_name=storage_class_name,
    )
    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=yaml.dump(manifest),
    )
    if not ok:
        return False, (out or "Failed to apply PVC").strip(), pvc_name
    return True, f"PVC '{pvc_name}' applied", pvc_name


# ---------------------------------------------------------------------------
# Gallery import Job overrides (PlatformSettings structured + YAML overlay)
# ---------------------------------------------------------------------------


def _deep_merge_dict(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """Naive deep-merge: mappings recurse; lists/scalars from overlay replace."""
    out: Dict[str, Any] = dict(base)
    for key, value in overlay.items():
        if (
            key in out
            and isinstance(out[key], dict)
            and isinstance(value, dict)
        ):
            out[key] = _deep_merge_dict(out[key], value)
        else:
            out[key] = value
    return out


def _find_or_create_named_container(
    containers: List[Any],
    name: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Return (containers list, named container dict), creating if missing."""
    normalized: List[Dict[str, Any]] = []
    found: Optional[Dict[str, Any]] = None
    for item in containers or []:
        if not isinstance(item, dict):
            continue
        c = dict(item)
        normalized.append(c)
        if c.get("name") == name:
            found = c
    if found is None:
        found = {"name": name}
        normalized.append(found)
    return normalized, found


def _merge_env_reassert(
    existing: Any,
    required: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """Keep overlay env entries; overwrite required keys from ``required``."""
    by_name: Dict[str, Dict[str, str]] = {}
    for item in existing or []:
        if isinstance(item, dict) and item.get("name"):
            by_name[str(item["name"])] = {
                k: v for k, v in item.items() if isinstance(k, str)
            }
    for item in required:
        name = item.get("name")
        if not name:
            continue
        prev = by_name.get(name, {"name": name})
        prev.update(item)
        by_name[name] = prev
    # Stable-ish order: required keys first, then extras alphabetically.
    required_names = [e["name"] for e in required if e.get("name")]
    ordered: List[Dict[str, str]] = []
    for n in required_names:
        if n in by_name:
            ordered.append(by_name.pop(n))
    for n in sorted(by_name.keys()):
        ordered.append(by_name[n])
    return ordered


def apply_gallery_import_job_overrides(
    job: Dict[str, Any],
    *,
    overrides: Dict[str, Any],
    required_env: List[Dict[str, str]],
    target_node: str,
    models_host_path: str,
    import_script: str,
    default_image: str,
    default_ttl: int = 86400,
) -> Dict[str, Any]:
    """Merge PlatformSettings gallery import knobs into a built Job.

    Precedence: base Job → pod YAML overlay → structured fields → required reassert.
    Raises ValueError on invalid overlay YAML.
    """
    from app.services.platform_settings_service import (
        GALLERY_IMPORT_TTL_DEFAULT,
        validate_gallery_import_pod_template_yaml,
    )

    ttl_default = default_ttl if default_ttl else GALLERY_IMPORT_TTL_DEFAULT
    spec = job.setdefault("spec", {})
    template = spec.setdefault("template", {})
    pod_spec = template.setdefault("spec", {})
    if not isinstance(pod_spec, dict):
        pod_spec = {}
        template["spec"] = pod_spec

    # 2) Advanced pod-template YAML overlay
    raw_yaml = overrides.get("pod_template_yaml")
    if raw_yaml:
        text = validate_gallery_import_pod_template_yaml(raw_yaml)
        if text:
            overlay = yaml.safe_load(text)
            if not isinstance(overlay, dict):
                raise ValueError(
                    "Gallery import pod template YAML must be a mapping (pod spec overlay)"
                )
            pod_spec = _deep_merge_dict(pod_spec, overlay)
            template["spec"] = pod_spec

    containers, import_ctr = _find_or_create_named_container(
        list(pod_spec.get("containers") or []),
        "import",
    )
    pod_spec["containers"] = containers

    # 3) Structured fields (form truthful — applied after overlay)
    image = overrides.get("image") or None
    if image:
        import_ctr["image"] = image
    elif not import_ctr.get("image"):
        import_ctr["image"] = default_image

    pull_policy = overrides.get("image_pull_policy") or None
    if pull_policy:
        import_ctr["imagePullPolicy"] = pull_policy
    elif not import_ctr.get("imagePullPolicy"):
        import_ctr["imagePullPolicy"] = "IfNotPresent"

    cpu_req = overrides.get("cpu_request") or None
    cpu_lim = overrides.get("cpu_limit") or None
    mem_req = overrides.get("memory_request") or None
    mem_lim = overrides.get("memory_limit") or None
    if cpu_req or cpu_lim or mem_req or mem_lim:
        resources = dict(import_ctr.get("resources") or {})
        requests = dict(resources.get("requests") or {})
        limits = dict(resources.get("limits") or {})
        if cpu_req:
            requests["cpu"] = cpu_req
        if mem_req:
            requests["memory"] = mem_req
        if cpu_lim:
            limits["cpu"] = cpu_lim
        if mem_lim:
            limits["memory"] = mem_lim
        if requests:
            resources["requests"] = requests
        if limits:
            resources["limits"] = limits
        import_ctr["resources"] = resources

    ttl = overrides.get("ttl_seconds")
    if ttl is not None and int(ttl) > 0:
        spec["ttlSecondsAfterFinished"] = int(ttl)
    elif "ttlSecondsAfterFinished" not in spec:
        spec["ttlSecondsAfterFinished"] = ttl_default

    # 4) Re-assert platform-owned fields
    spec["backoffLimit"] = 0
    pod_spec["restartPolicy"] = "Never"
    pod_spec["nodeName"] = target_node

    volumes = [
        dict(v) for v in (pod_spec.get("volumes") or []) if isinstance(v, dict)
    ]
    models_vol = next((v for v in volumes if v.get("name") == "models"), None)
    if models_vol is None:
        models_vol = {"name": "models"}
        volumes.append(models_vol)
    models_vol["hostPath"] = {
        "path": models_host_path,
        "type": "DirectoryOrCreate",
    }
    pod_spec["volumes"] = volumes

    import_ctr["name"] = "import"
    keep_overlay_command = bool(overrides.get("keep_overlay_command"))
    if not keep_overlay_command:
        import_ctr["command"] = ["/bin/bash", "-c"]
        import_ctr["args"] = [import_script]
    import_ctr["env"] = _merge_env_reassert(import_ctr.get("env"), required_env)

    mounts = [
        dict(m)
        for m in (import_ctr.get("volumeMounts") or [])
        if isinstance(m, dict)
    ]
    models_mount = next((m for m in mounts if m.get("name") == "models"), None)
    if models_mount is None:
        models_mount = {"name": "models"}
        mounts.append(models_mount)
    models_mount["mountPath"] = models_host_path
    import_ctr["volumeMounts"] = mounts

    # Ensure empty structured image still falls back if overlay wiped image
    if not import_ctr.get("image"):
        import_ctr["image"] = default_image

    return job


def start_import_job(
    db: Session,
    api_url: str,
    token: str,
    *,
    bucket: str,
    object_key: str,
    target_id: Optional[int],
    name: str,
    namespace: str,
    destination_kind: str,
    storage_size: Optional[str] = None,
    storage_class_name: Optional[str] = None,
    target_node: Optional[str] = None,
    delete_source_after_import: bool = True,
    chown_uid: int = 1000,
    chown_gid: int = 1000,
    operation_id: Optional[int] = None,
) -> Tuple[bool, str, Optional[str], Dict[str, Any]]:
    """Create the PVC (if needed) + import Job. Returns (ok, message, job_name, dest_info)."""
    # Gallery always uses PlatformSettings ephemeral S3 — never backups Garage.
    if destination_kind == "gallery":
        try:
            target = get_gallery_ephemeral_target(db)
        except ValueError as exc:
            return False, str(exc), None, {}
        # API owns delete after Job success; Job must not delete the object.
        delete_source_after_import = False
    else:
        target = get_s3_target(db, api_url, token, target_id=target_id)
    if not target.access_key or not target.secret_key:
        return False, "Storage target has no credentials configured yet", None, {}

    slug = hf_repo_slug(name)
    orig_filename = object_key.rsplit("/", 1)[-1] if object_key else name

    dest_info: Dict[str, Any] = {}
    pvc_name: Optional[str] = None
    import_script = _IMPORT_BASH_SCRIPT
    gallery_base: Optional[str] = None
    job_labels: Dict[str, str] = {
        LABEL_COMPONENT: LABEL_IMPORT_JOB_VALUE,
        LABEL_UPLOAD_SLUG: slug[:63],
        LABEL_DESTINATION_KIND: destination_kind,
    }

    if destination_kind == "pvc":
        size = (storage_size or "50Gi").strip() or "50Gi"
        ok_p, msg_p, pvc_name = apply_upload_pvc(
            slug=slug,
            namespace=namespace,
            storage_size=size,
            cluster_api_url=api_url,
            cluster_token=token,
            storage_class_name=storage_class_name,
        )
        if not ok_p:
            return False, msg_p, None, {}
        dest_dir = f"{UPLOAD_PVC_MOUNT_BASE}/{slug}"
        dest_info = {"pvc_name": pvc_name, "mount_path": dest_dir}
    elif destination_kind == "hostpath":
        if not (target_node or "").strip():
            return False, "target_node is required for hostpath destination", None, {}
        dest_dir = f"{LOCAL_UPLOAD_HOST_BASE}/{slug}"
        dest_info = {"target_node": target_node, "host_path": dest_dir}
    elif destination_kind == "gallery":
        if not (target_node or "").strip():
            return False, "target_node is required for gallery destination", None, {}
        directory_name, _, err = validate_gallery_model_name(name)
        if err or not directory_name:
            return False, err or "invalid gallery model name", None, {}
        gallery_base = (settings.gallery_models_base_path or "/srv/weaver/models").rstrip("/")
        staging_dir = f"{gallery_base}/.imports/{uuid4().hex}"
        try:
            final_dir = gallery_model_host_path(gallery_base, directory_name)
        except ValueError as exc:
            return False, str(exc), None, {}
        dest_dir = gallery_base
        dest_info = {
            "target_node": target_node,
            "host_path": final_dir,
            "staging_path": staging_dir,
            "gallery_model_name": directory_name,
            "bucket": bucket,
            "object_key": object_key,
        }
        import_script = _GALLERY_IMPORT_BASH_SCRIPT
        job_labels[LABEL_GALLERY_MODEL_NAME] = directory_name[:63]
        slug = directory_name
    else:
        return False, f"Unknown destination_kind '{destination_kind}' (expected 'pvc', 'hostpath', or 'gallery')", None, {}

    job_name = f"model-import-{slug}-{int(time.time())}"[:63].strip("-")

    env = [
        {"name": "S3_ENDPOINT", "value": target.endpoint},
        {"name": "S3_REGION", "value": target.region},
        {"name": "S3_ACCESS_KEY", "value": target.access_key},
        {"name": "S3_SECRET_KEY", "value": target.secret_key},
        {"name": "S3_BUCKET", "value": bucket},
        {"name": "S3_KEY", "value": object_key},
        {"name": "DEST_DIR", "value": dest_dir},
        {"name": "ORIG_FILENAME", "value": orig_filename},
        {"name": "CHOWN_UID", "value": str(chown_uid)},
        {"name": "CHOWN_GID", "value": str(chown_gid)},
        {"name": "DELETE_SOURCE", "value": "1" if delete_source_after_import else "0"},
    ]
    if destination_kind == "gallery":
        env.extend([
            {"name": "GALLERY_BASE", "value": gallery_base or dest_dir},
            {"name": "STAGING_DIR", "value": dest_info.get("staging_path", "")},
            {"name": "FINAL_DIR", "value": dest_info.get("host_path", "")},
            {"name": "MODEL_NAME", "value": dest_info.get("gallery_model_name", slug)},
        ])

    pod_spec: Dict[str, Any] = {
        "restartPolicy": "Never",
        "containers": [
            {
                "name": "import",
                "image": settings.model_import_image,
                "imagePullPolicy": "IfNotPresent",
                "command": ["/bin/bash", "-c"],
                "args": [import_script],
                "env": env,
                "volumeMounts": [{"name": "models", "mountPath": dest_dir}],
            }
        ],
    }
    if destination_kind == "pvc":
        pod_spec["volumes"] = [
            {"name": "models", "persistentVolumeClaim": {"claimName": pvc_name}}
        ]
    else:
        pod_spec["nodeName"] = target_node
        hp_type = "DirectoryOrCreate" if destination_kind in ("hostpath", "gallery") else "Directory"
        pod_spec["volumes"] = [
            {"name": "models", "hostPath": {"path": dest_dir, "type": hp_type}}
        ]

    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": job_name,
            "namespace": namespace,
            "labels": job_labels,
        },
        "spec": {
            "ttlSecondsAfterFinished": 86400,
            "backoffLimit": 0,
            "template": {
                "metadata": {"labels": {LABEL_COMPONENT: LABEL_IMPORT_JOB_VALUE}},
                "spec": pod_spec,
            },
        },
    }

    if destination_kind == "gallery":
        from app.services import platform_settings_service as ps

        overrides = ps.get_gallery_import_job_overrides(db)
        if overrides.get("script"):
            import_script = overrides["script"]
        try:
            apply_gallery_import_job_overrides(
                job,
                overrides=overrides,
                required_env=env,
                target_node=str(target_node),
                models_host_path=dest_dir,
                import_script=import_script,
                default_image=settings.model_import_image,
                default_ttl=86400,
            )
        except ValueError as exc:
            return False, str(exc), None, dest_info

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        api_url,
        token,
        stdin_data=yaml.dump(job),
    )
    if not ok:
        return False, out or "failed to create import job", None, dest_info

    if destination_kind == "gallery" and operation_id is not None:
        from app.services import model_import_operations as ops_svc

        ops_svc.update_operation(
            db,
            operation_id,
            job_name=job_name,
            phase="extracting",
            progress_percent=0,
            bucket=bucket,
            object_key=object_key,
        )

    return True, f"Import job '{job_name}' created", job_name, dest_info


# ---------------------------------------------------------------------------
# Job/PVC discovery + lifecycle (mirrors huggingface_service's shape)
# ---------------------------------------------------------------------------

def _is_not_found_error(output: str) -> bool:
    text = (output or "").lower()
    return "notfound" in text or "not found" in text


def _job_status_label(st: Optional[dict]) -> str:
    st = st or {}
    active = st.get("active") or 0
    try:
        active_n = int(active)
    except (TypeError, ValueError):
        active_n = 0
    if active_n > 0:
        return "Active"
    if st.get("succeeded"):
        return "Succeeded"
    if st.get("failed"):
        return "Failed"
    return "Pending"


def _env_from_pod_template(item: dict, env_name: str) -> str:
    spec = item.get("spec") or {}
    tpl = spec.get("template") or {}
    pod_spec = tpl.get("spec") or {}
    for c in pod_spec.get("containers") or []:
        for e in c.get("env") or []:
            if e.get("name") == env_name:
                val = e.get("value")
                if val is not None:
                    return str(val)
    return ""


def _pvc_claim_from_job(item: dict) -> str:
    spec = item.get("spec") or {}
    tpl = spec.get("template") or {}
    pod_spec = tpl.get("spec") or {}
    for vol in pod_spec.get("volumes") or []:
        pvc = vol.get("persistentVolumeClaim") or {}
        cn = pvc.get("claimName")
        if cn:
            return str(cn)
    return ""


def list_import_jobs(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Any]:
    ok, out = _run_kubectl(
        [
            "get",
            "jobs",
            "-n",
            namespace,
            "-l",
            f"{LABEL_COMPONENT}={LABEL_IMPORT_JOB_VALUE}",
            "-o",
            "json",
        ],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, out
    try:
        data = json.loads(out or "{}")
        items = []
        for item in data.get("items", []):
            md = item.get("metadata", {}) or {}
            st = item.get("status", {}) or {}
            labels = md.get("labels", {}) or {}
            spec = item.get("spec") or {}
            tpl = spec.get("template") or {}
            pod_spec = tpl.get("spec") or {}
            pvc_name = _pvc_claim_from_job(item)
            status_label = _job_status_label(st)
            phase = None
            job_name = md.get("name")
            if status_label in ("Active", "Pending") and job_name:
                logs_ok, logs = get_import_job_logs(
                    job_name, namespace, cluster_api_url, cluster_token, tail_lines=40,
                )
                if logs_ok:
                    phase = last_import_phase(logs)
            items.append(
                {
                    "name": job_name,
                    "creationTimestamp": md.get("creationTimestamp"),
                    "succeeded": st.get("succeeded"),
                    "failed": st.get("failed"),
                    "active": st.get("active"),
                    "status": status_label,
                    "upload_slug": labels.get(LABEL_UPLOAD_SLUG),
                    "destination_kind": labels.get(LABEL_DESTINATION_KIND),
                    "pvc_name": pvc_name or None,
                    "dest_dir": _env_from_pod_template(item, "DEST_DIR"),
                    "target_node": pod_spec.get("nodeName"),
                    "gallery_model_name": labels.get(LABEL_GALLERY_MODEL_NAME),
                    "phase": phase,
                }
            )
        items.sort(key=lambda x: x.get("creationTimestamp") or "", reverse=True)
        return True, {"jobs": items}
    except Exception as e:
        return False, str(e)


def _get_import_job_json(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Optional[dict], str]:
    ok_g, out_g = _run_kubectl(
        ["get", "job", job_name, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_g:
        if _is_not_found_error(out_g):
            return True, None, ""
        return False, None, out_g or f"Job '{job_name}' not found"
    try:
        job_obj = json.loads(out_g or "{}")
        labels = (job_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_IMPORT_JOB_VALUE:
            return False, None, "Refusing to operate on non-model-upload-import job"
        return True, job_obj, ""
    except Exception as e:
        return False, None, str(e)


def _terminate_import_job_resources(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_j, out_j = _run_kubectl(
        ["delete", "job", job_name, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_j and not _is_not_found_error(out_j):
        return False, out_j or "delete failed"

    _run_kubectl(
        [
            "delete",
            "pod",
            "-l",
            f"job-name={job_name}",
            "-n",
            namespace,
            "--ignore-not-found",
            "--wait=false",
            "--grace-period=0",
            "--force",
        ],
        cluster_api_url,
        cluster_token,
    )
    return True, ""


def _delete_associated_upload_pvc_if_present(
    *,
    pvc_name: Optional[str],
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    claim = (pvc_name or "").strip()
    if not claim:
        return True, "no associated PVC"

    ok_get, out_get = _run_kubectl(
        ["get", "pvc", claim, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_get:
        if _is_not_found_error(out_get):
            return True, f"PVC '{claim}' already removed"
        return False, out_get or f"Failed to inspect PVC '{claim}'"

    try:
        pvc_obj = json.loads(out_get or "{}")
        labels = (pvc_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_IMPORT_JOB_VALUE:
            return False, f"Refusing to delete associated non-upload PVC '{claim}'"
    except Exception as e:
        return False, f"Failed to parse PVC '{claim}': {e}"

    ok_del, out_del = _run_kubectl(
        ["delete", "pvc", claim, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_del and not _is_not_found_error(out_del):
        return False, out_del or f"Failed to delete PVC '{claim}'"

    return True, f"PVC '{claim}' deleted"


def stop_import_job(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_job, job_obj, err = _get_import_job_json(job_name, namespace, cluster_api_url, cluster_token)
    if not ok_job:
        return False, err
    pvc_name = _pvc_claim_from_job(job_obj) if job_obj else ""
    if job_obj is None:
        ok_pvc, msg_pvc = _delete_associated_upload_pvc_if_present(
            pvc_name=pvc_name, namespace=namespace,
            cluster_api_url=cluster_api_url, cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' already stopped or removed; {msg_pvc}"
        return True, f"Job '{job_name}' already stopped or removed; {msg_pvc}"

    status = _job_status_label(job_obj.get("status") or {})
    if status in ("Succeeded", "Failed"):
        ok_pvc, msg_pvc = _delete_associated_upload_pvc_if_present(
            pvc_name=pvc_name, namespace=namespace,
            cluster_api_url=cluster_api_url, cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' is already {status.lower()}; {msg_pvc}"
        return True, f"Job '{job_name}' is already {status.lower()}; {msg_pvc}"

    ok, out = _terminate_import_job_resources(job_name, namespace, cluster_api_url, cluster_token)
    if not ok:
        return False, out
    ok_pvc, msg_pvc = _delete_associated_upload_pvc_if_present(
        pvc_name=pvc_name, namespace=namespace,
        cluster_api_url=cluster_api_url, cluster_token=cluster_token,
    )
    if not ok_pvc:
        return False, f"Job '{job_name}' stopped; {msg_pvc}"
    return True, f"Job '{job_name}' stopped; {msg_pvc}"


def delete_import_job(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_job, job_obj, err = _get_import_job_json(job_name, namespace, cluster_api_url, cluster_token)
    if not ok_job:
        return False, err
    pvc_name = _pvc_claim_from_job(job_obj) if job_obj else ""
    if job_obj is None:
        ok_pvc, msg_pvc = _delete_associated_upload_pvc_if_present(
            pvc_name=pvc_name, namespace=namespace,
            cluster_api_url=cluster_api_url, cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' already removed; {msg_pvc}"
        return True, f"Job '{job_name}' already removed; {msg_pvc}"

    ok, out = _terminate_import_job_resources(job_name, namespace, cluster_api_url, cluster_token)
    if not ok:
        return False, out
    ok_pvc, msg_pvc = _delete_associated_upload_pvc_if_present(
        pvc_name=pvc_name, namespace=namespace,
        cluster_api_url=cluster_api_url, cluster_token=cluster_token,
    )
    if not ok_pvc:
        return False, f"Job '{job_name}' deleted; {msg_pvc}"
    return True, f"Job '{job_name}' deleted; {msg_pvc}"


def _find_pods_using_pvc(
    pvc_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, List[dict], str]:
    """Return (ok, pods_referencing_pvc, err). Each pod dict is the raw pod item."""
    ok, out = _run_kubectl(
        ["get", "pods", "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, [], out or "failed to list pods"
    try:
        items = (json.loads(out or "{}") or {}).get("items", [])
    except Exception as e:
        return False, [], str(e)
    matches = []
    for pod in items:
        vols = ((pod.get("spec") or {}).get("volumes")) or []
        for v in vols:
            if (v.get("persistentVolumeClaim") or {}).get("claimName") == pvc_name:
                matches.append(pod)
                break
    return True, matches, ""


def delete_upload_pvc(
    pvc_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_g, out_g = _run_kubectl(
        ["get", "pvc", pvc_name, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_g:
        return False, out_g or f"PVC '{pvc_name}' not found"
    try:
        pvc_obj = json.loads(out_g or "{}")
        labels = (pvc_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_IMPORT_JOB_VALUE:
            return False, "Refusing to delete: not a WeaverAI model-upload volume"
    except Exception as e:
        return False, str(e)

    ok_pods, pods, err_pods = _find_pods_using_pvc(pvc_name, namespace, cluster_api_url, cluster_token)
    if not ok_pods:
        return False, err_pods or f"Failed to check pods using PVC '{pvc_name}'"

    safe_job_names = set()
    for pod in pods:
        pod_labels = (pod.get("metadata") or {}).get("labels") or {}
        phase = (pod.get("status") or {}).get("phase")
        job_name = pod_labels.get("job-name")
        is_terminal = phase in ("Succeeded", "Failed")
        if pod_labels.get(LABEL_COMPONENT) == LABEL_IMPORT_JOB_VALUE and job_name and is_terminal:
            safe_job_names.add(job_name)
            continue
        pod_name = (pod.get("metadata") or {}).get("name", "unknown")
        if pod_labels.get(LABEL_COMPONENT) == LABEL_IMPORT_JOB_VALUE:
            return False, (
                f"Cannot delete PVC '{pvc_name}': a model import job is still using it "
                f"(pod '{pod_name}', status '{phase or 'Unknown'}'). Stop or wait for the import to finish first."
            )
        deployment_hint = pod_labels.get("app")
        where = f"deployment '{deployment_hint}'" if deployment_hint else f"pod '{pod_name}'"
        return False, (
            f"Cannot delete PVC '{pvc_name}': it is currently in use by {where}. "
            f"Stop the inference deployment using this model before deleting its volume."
        )

    for job_name in safe_job_names:
        _terminate_import_job_resources(job_name, namespace, cluster_api_url, cluster_token)

    ok, out = _run_kubectl(
        ["delete", "pvc", pvc_name, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok and not _is_not_found_error(out):
        return False, out or "delete failed"
    return True, f"PVC '{pvc_name}' deletion initiated; it may take a few seconds to fully release."


def get_import_job_logs(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    tail_lines: int = 500,
) -> Tuple[bool, str]:
    """Fully generic over job name/namespace — delegate straight to huggingface_service."""
    return _hf_get_job_logs(job_name, namespace, cluster_api_url, cluster_token, tail_lines=tail_lines)
