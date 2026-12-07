"""S3/Garage credential discovery for MCP/agent access.

Enumerates Kubernetes Secrets created by Garage's createBucket.sh
(secret name pattern: <bucket>-bucket-secret with keys access-key-id,
secret-key, key-name, bucket-name). Optionally discovers a public
endpoint via the installed Gateway hostname pattern.

Admin-only credential disclosure; listing is read-only.
"""

import base64
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from kubernetes import client
from kubernetes.client.rest import ApiException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import models
from app.api.auth import get_current_user, get_role_name
from app.database import get_db
from app.services import backup_service, cluster_service


router = APIRouter(prefix="/api/s3", tags=["s3"])
logger = logging.getLogger(__name__)


SECRET_SUFFIX = "-bucket-secret"
GARAGE_HOSTNAME_PREFIX = "garage-api"
GARAGE_INTERNAL_HOST = "garage.platform.svc.cluster.local"
GARAGE_INTERNAL_PORT = 3900


class S3BucketSummary(BaseModel):
    namespace: str
    secret_name: str
    bucket_name: Optional[str] = None
    key_name: Optional[str] = None
    endpoint: Optional[str] = None


class S3BucketCredentials(BaseModel):
    namespace: str
    secret_name: str
    bucket_name: str
    key_name: Optional[str] = None
    access_key_id: str
    secret_access_key: str
    endpoint: str
    region: str = "garage"


def _require_admin(db: Session, user: models.User) -> None:
    role = get_role_name(db, user)
    if role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")


def _api_client_for_current(db: Session) -> client.ApiClient:
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()  # noqa: E712
    if not cluster:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No connected cluster")

    cfg = client.Configuration()
    cfg.host = cluster.api_url.rstrip("/")
    cfg.api_key_prefix["authorization"] = "Bearer"
    cfg.api_key["authorization"] = cluster.token
    cfg.verify_ssl = False
    return client.ApiClient(cfg)


def _resolve_endpoint(db: Session) -> str:
    """Prefer https://garage-api.<gateway-domain>; fallback to in-cluster svc.

    Delegates the gateway-hostname lookup to the shared
    ``backup_service.resolve_public_endpoint`` (a garage-typed target here is
    a stand-in — its ``endpoint``/other fields are irrelevant for a garage
    target, only ``type`` is inspected).
    """
    fallback = f"http://{GARAGE_INTERNAL_HOST}:{GARAGE_INTERNAL_PORT}"
    stub_target = models.BackupStorageTarget(type="garage", endpoint=fallback, bucket="", region="garage")
    return backup_service.resolve_public_endpoint(db, stub_target)


def _decode(secret_data: dict, key: str) -> Optional[str]:
    raw = secret_data.get(key)
    if raw is None:
        return None
    try:
        return base64.b64decode(raw).decode("utf-8")
    except Exception:
        return None


@router.get("/buckets", response_model=List[S3BucketSummary])
def list_s3_buckets(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List Garage bucket-secrets across all namespaces. No secret values."""
    api = _api_client_for_current(db)
    v1 = client.CoreV1Api(api)
    try:
        secrets = v1.list_secret_for_all_namespaces(timeout_seconds=20)
    except ApiException as e:
        raise HTTPException(status_code=502, detail=f"Kubernetes error: {e.reason}")

    endpoint = _resolve_endpoint(db)
    out: List[S3BucketSummary] = []
    for s in secrets.items:
        name = (s.metadata.name or "")
        if not name.endswith(SECRET_SUFFIX):
            continue
        data = s.data or {}
        bucket = _decode(data, "bucket-name") or name[: -len(SECRET_SUFFIX)]
        key_name = _decode(data, "key-name")
        out.append(
            S3BucketSummary(
                namespace=s.metadata.namespace,
                secret_name=name,
                bucket_name=bucket,
                key_name=key_name,
                endpoint=endpoint,
            )
        )
    return out


@router.get(
    "/buckets/{namespace}/{secret_name}/credentials",
    response_model=S3BucketCredentials,
)
def get_s3_bucket_credentials(
    namespace: str,
    secret_name: str,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return decoded S3 credentials for a Garage bucket-secret. Admin only."""
    _require_admin(db, current_user)

    if not secret_name.endswith(SECRET_SUFFIX):
        raise HTTPException(status_code=400, detail=f"secret_name must end with '{SECRET_SUFFIX}'")

    api = _api_client_for_current(db)
    v1 = client.CoreV1Api(api)
    try:
        s = v1.read_namespaced_secret(name=secret_name, namespace=namespace)
    except ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail="Secret not found")
        raise HTTPException(status_code=502, detail=f"Kubernetes error: {e.reason}")

    data = s.data or {}
    access = _decode(data, "access-key-id")
    secret = _decode(data, "secret-key")
    bucket = _decode(data, "bucket-name") or secret_name[: -len(SECRET_SUFFIX)]
    if not (access and secret):
        raise HTTPException(
            status_code=500,
            detail="Secret missing access-key-id or secret-key fields",
        )

    return S3BucketCredentials(
        namespace=namespace,
        secret_name=secret_name,
        bucket_name=bucket,
        key_name=_decode(data, "key-name"),
        access_key_id=access,
        secret_access_key=secret,
        endpoint=_resolve_endpoint(db),
    )
