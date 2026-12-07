"""Shared helpers for the singleton-ish `PlatformSettings` row -- the
admin-editable default namespace new installs/backups/dumps fall back to,
plus Model Gallery ephemeral S3 credentials.

Mirrors `services/assistant_tools.get_or_create_settings`'s pattern. Forward-only
in effect: changing `default_namespace` never moves already-installed
components, it only changes what new call sites default to going forward.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app import models
from app.config import settings

# UI placeholders / defaults when the admin has not saved values yet.
GALLERY_EPHEMERAL_BUCKET_PLACEHOLDER = "platform-api-ephemeral"
GALLERY_EPHEMERAL_ENDPOINT_PLACEHOLDER = "http://garage.platform.svc:3900"
GALLERY_EPHEMERAL_PUBLIC_ENDPOINT_PLACEHOLDER = "https://garage-api.example.com"
GALLERY_EPHEMERAL_REGION_PLACEHOLDER = "us-east-1"
GALLERY_IMPORT_IMAGE_PLACEHOLDER = f"{settings.weaverai_registry_host}/library/python-boto3:3.11-slim"
GALLERY_IMPORT_PULL_POLICIES = frozenset({"IfNotPresent", "Always", "Never"})
GALLERY_IMPORT_TTL_DEFAULT = 86400


def get_or_create_settings(db: Session) -> models.PlatformSettings:
    """There's exactly one (singleton-ish) PlatformSettings row. Seeds
    `default_namespace` from `settings.default_namespace` (app/config.py) the
    first time this row is created; after that, only the admin-facing PUT
    endpoint (`api/management.py`) changes it."""
    row = db.query(models.PlatformSettings).first()
    if row is None:
        row = models.PlatformSettings(default_namespace=settings.default_namespace)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def get_default_namespace(db: Session) -> str:
    """Current admin-configured default namespace. No caching -- reads the row
    fresh every call, matching this app's multi-worker deployment model (each
    worker independently re-reads, same as assistant catalog_version)."""
    return get_or_create_settings(db).default_namespace


def _strip(value: Optional[str]) -> str:
    return (value or "").strip()


def validate_gallery_import_pod_template_yaml(raw: Optional[str]) -> Optional[str]:
    """Normalize / validate Advanced pod-template YAML. Empty → None.
    Raises ValueError if YAML is invalid or not a mapping."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        import yaml
        parsed = yaml.safe_load(text)
    except Exception as exc:
        raise ValueError(f"Invalid gallery import pod template YAML: {exc}") from exc
    if parsed is None:
        return None
    if not isinstance(parsed, dict):
        raise ValueError(
            "Gallery import pod template YAML must be a mapping (pod spec overlay)"
        )
    return text


def gallery_ephemeral_configured(db: Session) -> bool:
    """True when all required ephemeral S3 fields are present (public endpoint optional)."""
    row = get_or_create_settings(db)
    return bool(
        _strip(row.gallery_ephemeral_bucket)
        and _strip(row.gallery_ephemeral_endpoint)
        and _strip(row.gallery_ephemeral_access_key)
        and _strip(row.gallery_ephemeral_secret_key)
    )


def settings_to_response(row: models.PlatformSettings) -> Dict[str, Any]:
    """Serialize PlatformSettings for the admin API (secret never echoed)."""
    return {
        "default_namespace": row.default_namespace,
        "gallery_ephemeral_bucket": row.gallery_ephemeral_bucket,
        "gallery_ephemeral_endpoint": row.gallery_ephemeral_endpoint,
        "gallery_ephemeral_public_endpoint": row.gallery_ephemeral_public_endpoint,
        "gallery_ephemeral_region": row.gallery_ephemeral_region,
        "gallery_ephemeral_access_key": row.gallery_ephemeral_access_key,
        "gallery_ephemeral_secret_key_configured": bool(_strip(row.gallery_ephemeral_secret_key)),
        "gallery_import_image": row.gallery_import_image,
        "gallery_import_image_pull_policy": row.gallery_import_image_pull_policy,
        "gallery_import_cpu_request": row.gallery_import_cpu_request,
        "gallery_import_cpu_limit": row.gallery_import_cpu_limit,
        "gallery_import_memory_request": row.gallery_import_memory_request,
        "gallery_import_memory_limit": row.gallery_import_memory_limit,
        "gallery_import_ttl_seconds": row.gallery_import_ttl_seconds,
        "gallery_import_pod_template_yaml": row.gallery_import_pod_template_yaml,
        "gallery_import_script": row.gallery_import_script,
        "gallery_import_keep_overlay_command": bool(
            getattr(row, "gallery_import_keep_overlay_command", False)
        ),
        "gallery_import_default_script": _default_gallery_import_script(),
        "gallery_ctr_image": row.gallery_ctr_image,
        "gallery_ctr_image_pull_policy": row.gallery_ctr_image_pull_policy,
        "gallery_vllm_source_image": row.gallery_vllm_source_image,
        "gallery_vllm_cpu_source_image": row.gallery_vllm_cpu_source_image,
        "gallery_ctr_default_image": settings.gallery_ctr_image,
        "gallery_vllm_default_source_image": settings.gallery_vllm_source_image,
        "gallery_vllm_default_cpu_source_image": settings.gallery_vllm_cpu_source_image,
    }


def _default_gallery_import_script() -> str:
    from app.services.model_upload_service import get_default_gallery_import_script

    return get_default_gallery_import_script()


def update_settings(
    db: Session,
    *,
    default_namespace: str,
    gallery_ephemeral_bucket: Optional[str] = None,
    gallery_ephemeral_endpoint: Optional[str] = None,
    gallery_ephemeral_public_endpoint: Optional[str] = None,
    gallery_ephemeral_region: Optional[str] = None,
    gallery_ephemeral_access_key: Optional[str] = None,
    gallery_ephemeral_secret_key: Optional[str] = None,
    gallery_import_image: Optional[str] = None,
    gallery_import_image_pull_policy: Optional[str] = None,
    gallery_import_cpu_request: Optional[str] = None,
    gallery_import_cpu_limit: Optional[str] = None,
    gallery_import_memory_request: Optional[str] = None,
    gallery_import_memory_limit: Optional[str] = None,
    gallery_import_ttl_seconds: Optional[int] = None,
    gallery_import_pod_template_yaml: Optional[str] = None,
    gallery_import_script: Optional[str] = None,
    gallery_import_keep_overlay_command: Optional[bool] = None,
    gallery_ctr_image: Optional[str] = None,
    gallery_ctr_image_pull_policy: Optional[str] = None,
    gallery_vllm_source_image: Optional[str] = None,
    gallery_vllm_cpu_source_image: Optional[str] = None,
) -> models.PlatformSettings:
    row = get_or_create_settings(db)
    ns = _strip(default_namespace)
    if not ns:
        raise ValueError("default_namespace is required")
    row.default_namespace = ns

    # None means "field omitted" for optional clients; we still accept explicit
    # empty string to clear non-secret fields.
    if gallery_ephemeral_bucket is not None:
        row.gallery_ephemeral_bucket = _strip(gallery_ephemeral_bucket) or None
    if gallery_ephemeral_endpoint is not None:
        row.gallery_ephemeral_endpoint = _strip(gallery_ephemeral_endpoint) or None
    if gallery_ephemeral_public_endpoint is not None:
        row.gallery_ephemeral_public_endpoint = (
            _strip(gallery_ephemeral_public_endpoint).rstrip("/") or None
        )
    if gallery_ephemeral_region is not None:
        row.gallery_ephemeral_region = _strip(gallery_ephemeral_region) or None
    if gallery_ephemeral_access_key is not None:
        row.gallery_ephemeral_access_key = _strip(gallery_ephemeral_access_key) or None
    # Write-only secret: blank/None keeps the existing value.
    secret = _strip(gallery_ephemeral_secret_key) if gallery_ephemeral_secret_key is not None else ""
    if secret:
        row.gallery_ephemeral_secret_key = secret

    if gallery_import_image is not None:
        row.gallery_import_image = _strip(gallery_import_image) or None
    if gallery_import_image_pull_policy is not None:
        policy = _strip(gallery_import_image_pull_policy)
        if policy and policy not in GALLERY_IMPORT_PULL_POLICIES:
            raise ValueError(
                "gallery_import_image_pull_policy must be IfNotPresent, Always, or Never"
            )
        row.gallery_import_image_pull_policy = policy or None
    if gallery_import_cpu_request is not None:
        row.gallery_import_cpu_request = _strip(gallery_import_cpu_request) or None
    if gallery_import_cpu_limit is not None:
        row.gallery_import_cpu_limit = _strip(gallery_import_cpu_limit) or None
    if gallery_import_memory_request is not None:
        row.gallery_import_memory_request = _strip(gallery_import_memory_request) or None
    if gallery_import_memory_limit is not None:
        row.gallery_import_memory_limit = _strip(gallery_import_memory_limit) or None
    if gallery_import_ttl_seconds is not None:
        if gallery_import_ttl_seconds < 0:
            raise ValueError("gallery_import_ttl_seconds must be >= 0")
        # 0 clears to platform default (86400) at Job create time.
        row.gallery_import_ttl_seconds = (
            gallery_import_ttl_seconds if gallery_import_ttl_seconds > 0 else None
        )
    if gallery_import_pod_template_yaml is not None:
        row.gallery_import_pod_template_yaml = validate_gallery_import_pod_template_yaml(
            gallery_import_pod_template_yaml
        )
    if gallery_import_script is not None:
        text = gallery_import_script.strip()
        row.gallery_import_script = text or None
    if gallery_import_keep_overlay_command is not None:
        row.gallery_import_keep_overlay_command = bool(gallery_import_keep_overlay_command)

    if gallery_ctr_image is not None:
        row.gallery_ctr_image = _strip(gallery_ctr_image) or None
    if gallery_ctr_image_pull_policy is not None:
        policy = _strip(gallery_ctr_image_pull_policy)
        if policy and policy not in GALLERY_IMPORT_PULL_POLICIES:
            raise ValueError(
                "gallery_ctr_image_pull_policy must be IfNotPresent, Always, or Never"
            )
        row.gallery_ctr_image_pull_policy = policy or None
    if gallery_vllm_source_image is not None:
        row.gallery_vllm_source_image = _strip(gallery_vllm_source_image) or None
    if gallery_vllm_cpu_source_image is not None:
        row.gallery_vllm_cpu_source_image = _strip(gallery_vllm_cpu_source_image) or None

    db.commit()
    db.refresh(row)
    return row


def get_gallery_import_job_overrides(db: Session) -> Dict[str, Any]:
    """Return normalized gallery import Job overrides for Job builders."""
    row = get_or_create_settings(db)
    return {
        "image": _strip(row.gallery_import_image) or None,
        "image_pull_policy": _strip(row.gallery_import_image_pull_policy) or None,
        "cpu_request": _strip(row.gallery_import_cpu_request) or None,
        "cpu_limit": _strip(row.gallery_import_cpu_limit) or None,
        "memory_request": _strip(row.gallery_import_memory_request) or None,
        "memory_limit": _strip(row.gallery_import_memory_limit) or None,
        "ttl_seconds": row.gallery_import_ttl_seconds,
        "pod_template_yaml": (row.gallery_import_pod_template_yaml or "").strip() or None,
        "script": (row.gallery_import_script or "").strip() or None,
        "keep_overlay_command": bool(
            getattr(row, "gallery_import_keep_overlay_command", False)
        ),
    }


def get_gallery_ctr_job_overrides(db: Session) -> Dict[str, Any]:
    """Return normalized gallery ctr / vLLM-check Job overrides."""
    row = get_or_create_settings(db)
    return {
        "image": _strip(row.gallery_ctr_image) or None,
        "image_pull_policy": _strip(row.gallery_ctr_image_pull_policy) or None,
        "vllm_source_image": _strip(row.gallery_vllm_source_image) or None,
        "vllm_cpu_source_image": _strip(row.gallery_vllm_cpu_source_image) or None,
    }


def resolve_gallery_ephemeral_creds(
    db: Session,
    *,
    bucket: Optional[str] = None,
    endpoint: Optional[str] = None,
    region: Optional[str] = None,
    access_key: Optional[str] = None,
    secret_key: Optional[str] = None,
) -> Tuple[str, str, str, str, str]:
    """Merge form overrides with stored settings. Raises ValueError if incomplete."""
    row = get_or_create_settings(db)
    resolved_bucket = _strip(bucket) or _strip(row.gallery_ephemeral_bucket)
    resolved_endpoint = _strip(endpoint) or _strip(row.gallery_ephemeral_endpoint)
    resolved_region = (
        _strip(region)
        or _strip(row.gallery_ephemeral_region)
        or GALLERY_EPHEMERAL_REGION_PLACEHOLDER
    )
    resolved_access = _strip(access_key) or _strip(row.gallery_ephemeral_access_key)
    resolved_secret = _strip(secret_key) or _strip(row.gallery_ephemeral_secret_key)
    missing = []
    if not resolved_bucket:
        missing.append("bucket")
    if not resolved_endpoint:
        missing.append("endpoint")
    if not resolved_access:
        missing.append("access_key")
    if not resolved_secret:
        missing.append("secret_key")
    if missing:
        raise ValueError(
            "Gallery ephemeral S3 is not fully configured (missing: "
            + ", ".join(missing)
            + "). Set it under Management → Platform."
        )
    return (
        resolved_bucket,
        resolved_endpoint,
        resolved_region,
        resolved_access,
        resolved_secret,
    )


def test_gallery_ephemeral_connection(
    db: Session,
    *,
    bucket: Optional[str] = None,
    endpoint: Optional[str] = None,
    region: Optional[str] = None,
    access_key: Optional[str] = None,
    secret_key: Optional[str] = None,
) -> Tuple[bool, str]:
    """Cheap HeadBucket against the ephemeral target (form overrides allowed)."""
    try:
        bkt, ep, reg, ak, sk = resolve_gallery_ephemeral_creds(
            db,
            bucket=bucket,
            endpoint=endpoint,
            region=region,
            access_key=access_key,
            secret_key=secret_key,
        )
    except ValueError as exc:
        return False, str(exc)

    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import ClientError
    except ImportError:
        return False, "boto3 is not installed on the platform API"

    client = boto3.client(
        "s3",
        endpoint_url=ep,
        region_name=reg,
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    try:
        client.head_bucket(Bucket=bkt)
    except ClientError as exc:
        code = (exc.response or {}).get("Error", {}).get("Code", "")
        msg = (exc.response or {}).get("Error", {}).get("Message", "") or str(exc)
        return False, f"HeadBucket failed ({code or 'error'}): {msg}"
    except Exception as exc:
        return False, f"Could not reach ephemeral S3: {exc}"
    return True, f"Connected to bucket '{bkt}' at {ep}"
