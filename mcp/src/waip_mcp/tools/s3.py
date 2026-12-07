"""S3 / Garage object-storage tools.

Discovers Garage bucket-secrets via the platform backend
(`/api/s3/buckets[/{ns}/{secret}/credentials]`) and talks S3 directly
with boto3 in path-style (Garage requires path addressing).

`bucket_ref` is `"<namespace>/<secret_name>"` -- the secret_name pattern
is `<bucket>-bucket-secret`. Use `s3_buckets_list` to discover refs.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError

from ..client import request, endpoint
from ..config import settings
from ..server import mcp


# In-process cred cache keyed by bucket_ref. TTL keeps creds short-lived.
_CREDS_TTL_SEC = 300
_creds_cache: dict[str, tuple[float, dict]] = {}


def _split_ref(bucket_ref: str) -> tuple[str, str]:
    if "/" not in bucket_ref:
        raise ToolError(f"bucket_ref must be 'namespace/secret_name', got: {bucket_ref!r}")
    ns, secret = bucket_ref.split("/", 1)
    if not ns or not secret:
        raise ToolError(f"Invalid bucket_ref: {bucket_ref!r}")
    return ns, secret


async def _get_creds(bucket_ref: str) -> dict:
    now = time.time()
    cached = _creds_cache.get(bucket_ref)
    if cached and cached[0] > now:
        return cached[1]

    ns, secret = _split_ref(bucket_ref)
    creds = await request(
        "GET", f"/api/s3/buckets/{ns}/{secret}/credentials"
    )
    _creds_cache[bucket_ref] = (now + _CREDS_TTL_SEC, creds)
    return creds


def _build_client(creds: dict):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=creds["endpoint"],
        aws_access_key_id=creds["access_key_id"],
        aws_secret_access_key=creds["secret_access_key"],
        region_name=creds.get("region", "garage"),
        verify=settings.verify_tls,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


async def _client_for(bucket_ref: str) -> tuple[Any, str]:
    creds = await _get_creds(bucket_ref)
    return _build_client(creds), creds["bucket_name"]


def _to_thread(fn, *args, **kwargs):
    return asyncio.to_thread(fn, *args, **kwargs)


# ----------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------


@endpoint("GET", "/api/s3/buckets")
@mcp.tool
async def s3_buckets_list() -> list[dict]:
    """List Garage S3 buckets discovered as `*-bucket-secret` Kubernetes Secrets.

    Returns: [{namespace, secret_name, bucket_name, key_name, endpoint}].
    Use the returned `namespace` + `secret_name` joined by '/' as
    `bucket_ref` in the other s3_* tools.
    """
    return await request("GET", "/api/s3/buckets")


@mcp.tool
async def s3_objects_list(
    bucket_ref: str,
    prefix: str | None = None,
    max_keys: int = 1000,
) -> dict:
    """List objects in a Garage bucket. Returns {keys, count, is_truncated}."""
    s3, bucket = await _client_for(bucket_ref)
    kwargs = {"Bucket": bucket, "MaxKeys": max(1, min(int(max_keys), 1000))}
    if prefix:
        kwargs["Prefix"] = prefix
    resp = await _to_thread(s3.list_objects_v2, **kwargs)
    keys = [
        {"key": o["Key"], "size": o.get("Size"), "last_modified": str(o.get("LastModified"))}
        for o in resp.get("Contents") or []
    ]
    return {
        "keys": keys,
        "count": len(keys),
        "is_truncated": bool(resp.get("IsTruncated")),
    }


@mcp.tool
async def s3_object_head(bucket_ref: str, key: str) -> dict:
    """HEAD an object: size, content-type, etag, last-modified, metadata."""
    s3, bucket = await _client_for(bucket_ref)
    try:
        resp = await _to_thread(s3.head_object, Bucket=bucket, Key=key)
    except Exception as e:  # botocore ClientError surfaces 404 as NoSuchKey
        raise ToolError(f"head failed: {e}")
    return {
        "key": key,
        "size": resp.get("ContentLength"),
        "content_type": resp.get("ContentType"),
        "etag": resp.get("ETag"),
        "last_modified": str(resp.get("LastModified")),
        "metadata": resp.get("Metadata") or {},
    }


@mcp.tool
async def s3_object_upload(
    bucket_ref: str,
    key: str,
    file_path: str,
    content_type: str | None = None,
) -> dict:
    """Upload a local file to a Garage bucket. Multipart for large files."""
    p = Path(file_path)
    if not p.is_file():
        raise ToolError(f"File not found: {file_path}")

    s3, bucket = await _client_for(bucket_ref)
    extra_args = {"ContentType": content_type} if content_type else None

    def _upload():
        s3.upload_file(str(p), bucket, key, ExtraArgs=extra_args)

    await _to_thread(_upload)
    return {
        "bucket": bucket,
        "key": key,
        "size_bytes": p.stat().st_size,
    }


@mcp.tool
async def s3_object_download(
    bucket_ref: str,
    key: str,
    file_path: str,
) -> dict:
    """Download an object to a local file."""
    p = Path(file_path)
    p.parent.mkdir(parents=True, exist_ok=True)

    s3, bucket = await _client_for(bucket_ref)

    def _download():
        s3.download_file(bucket, key, str(p))

    await _to_thread(_download)
    return {
        "bucket": bucket,
        "key": key,
        "file_path": str(p),
        "size_bytes": p.stat().st_size,
    }


@mcp.tool
async def s3_object_delete(bucket_ref: str, key: str) -> dict:
    """Delete a single object from a Garage bucket."""
    s3, bucket = await _client_for(bucket_ref)
    await _to_thread(s3.delete_object, Bucket=bucket, Key=key)
    return {"bucket": bucket, "key": key, "deleted": True}


@mcp.tool
async def s3_object_presign(
    bucket_ref: str,
    key: str,
    method: str = "get",
    expires_sec: int = 3600,
) -> dict:
    """Generate a presigned URL for direct object access. method: get|put."""
    op = {"get": "get_object", "put": "put_object"}.get(method.lower())
    if not op:
        raise ToolError(f"Unsupported method '{method}' (use get|put)")
    s3, bucket = await _client_for(bucket_ref)
    url = await _to_thread(
        s3.generate_presigned_url,
        op,
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=int(expires_sec),
    )
    return {"url": url, "method": method, "expires_in_seconds": int(expires_sec)}
