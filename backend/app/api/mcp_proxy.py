"""Proxy installed MCPs through the platform with WAIP auth + audit."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse, Response
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.services import identity_assertion
from app.services.mcp_introspect import DEFAULT_MCP_PATH
from app.services.ssrf_guard import UnsafeUpstreamUrlError, assert_public_http_url


router = APIRouter(prefix="/api/mcp-proxy", tags=["mcp-store-proxy"])
logger = logging.getLogger(__name__)

# Per-install concurrency guard (acquire blocks until a slot frees up).
# v1 doesn't surface 429; bound queueing is good enough at expected traffic.
_semaphores: dict[str, asyncio.Semaphore] = {}
_DEFAULT_CONCURRENCY = 16


def _sem(name: str) -> asyncio.Semaphore:
    s = _semaphores.get(name)
    if s is None:
        s = asyncio.Semaphore(_DEFAULT_CONCURRENCY)
        _semaphores[name] = s
    return s


# Headers FastAPI/Starlette recompute themselves; forwarding the upstream's
# values would conflict (e.g. stale content-length once we've already read
# the body, or transfer-encoding when Starlette re-chunks the stream).
_HOP_BY_HOP_HEADERS = {"content-length", "content-encoding", "transfer-encoding", "connection"}


def _forwardable_headers(upstream_headers: httpx.Headers) -> dict[str, str]:
    return {k: v for k, v in upstream_headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS}


def _extract_tool_name(body: bytes) -> Optional[str]:
    """Best-effort pull of the MCP tool name out of a tools/call JSON-RPC body.

    Every other RPC method (initialize, tools/list, notifications/*) has no
    tool name to record, so this is the only shape worth parsing.
    """
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("method") != "tools/call":
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    name = params.get("name")
    return name if isinstance(name, str) else None


def _attach_identity(headers: dict[str, str], request: Request, db: Session, entry_name: str) -> None:
    try:
        identity = identity_assertion.identity_of(getattr(request.state, "user", None), request, db)
        if identity:
            headers[identity_assertion.IDENTITY_HEADER] = identity_assertion.mint(
                db, identity, identity_assertion.audience_for(entry_name)
            )
    except Exception:
        # Never fail the call over this: the MCP server sees an anonymous caller instead.
        logger.warning("mcp-proxy %s: could not attach caller identity", entry_name, exc_info=True)


def _check_rbac(request: Request, entry: models.McpEntry) -> None:
    manifest = entry.manifest_json or {}
    role = getattr(request.state, "role", None)
    if role == "admin":
        return
    if manifest.get("public"):
        return
    allowed = manifest.get("allowed_roles") or []
    if role in allowed:
        return
    raise HTTPException(status_code=403, detail="forbidden")


async def _resolve_upstream_auth(secret_ref: Optional[str], header: str, db=None) -> dict[str, str]:
    if not secret_ref:
        return {}
    try:
        from app import models
        from app.services.kubectl_runner import run_kubectl
        import base64
        ns, secret_name = secret_ref.split("/", 1)
        # Resolve the connected cluster for credentials.
        cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first() if db else None
        if not cluster:
            logger.warning("_resolve_upstream_auth: no connected cluster, cannot read secret %s", secret_ref)
            return {}
        success, out = run_kubectl(
            ["-n", ns, "get", "secret", secret_name, "-o", "jsonpath={.data.token}"],
            cluster.api_url,
            cluster.token,
        )
        if not success:
            logger.warning("_resolve_upstream_auth: kubectl failed for %s: %s", secret_ref, out)
            return {}
        return {header: base64.b64decode(out.strip()).decode()}
    except Exception:
        logger.warning("_resolve_upstream_auth: error reading secret %s", secret_ref, exc_info=True)
        return {}


@router.api_route("/{name}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy(name: str, path: str, request: Request, db: Session = Depends(get_db)):
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if not inst:
        raise HTTPException(status_code=404, detail="not installed")
    entry = db.query(models.McpEntry).filter_by(name=name, version=inst.version).first()
    if not entry:
        raise HTTPException(status_code=404, detail="entry missing")
    _check_rbac(request, entry)

    sem = _sem(name)

    if entry.kind == "external":
        base = (entry.upstream_url or "").rstrip("/")
        try:
            assert_public_http_url(base)
        except UnsafeUpstreamUrlError as e:
            # Re-checked at request time (not just at publish time) in case DNS for
            # the upstream host changed since registration (rebinding) or the entry
            # predates this guard.
            logger.warning("mcp-proxy %s: refusing unsafe upstream_url: %s", name, e)
            raise HTTPException(status_code=502, detail="upstream target is not allowed") from e
        upstream_headers = await _resolve_upstream_auth(
            entry.upstream_secret_ref,
            (entry.manifest_json or {}).get("upstream_auth", {}).get("header", "Authorization"),
            db=db,
        )
        effective_path = path
    else:
        if not inst.service_url:
            raise HTTPException(status_code=503, detail="service URL not set")
        base = inst.service_url.rstrip("/")
        upstream_headers = {}
        effective_path = path or DEFAULT_MCP_PATH

    target = f"{base}/{effective_path}" if effective_path else base
    body = await request.body()
    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in {"host", "authorization", "content-length"}
        and not k.lower().startswith(identity_assertion.RESERVED_HEADER_PREFIX)
    }
    fwd_headers.update(upstream_headers)
    if entry.kind != "external":
        # In-cluster MCPs get the caller's identity, signed and bound to this entry.
        # External upstreams never see it.
        _attach_identity(fwd_headers, request, db, name)

    started = time.time()
    status_code = 0
    audit = (entry.manifest_json or {}).get("audit", True)
    user = getattr(request.state, "user", None)
    tool_name = _extract_tool_name(body)

    def _write_audit(code: int) -> None:
        if not audit:
            return
        db.add(models.McpAuditLog(
            entry_name=name,
            caller=getattr(user, "username", None) if user else None,
            tool=tool_name,
            status_code=code or None,
            latency_ms=int((time.time() - started) * 1000),
        ))
        try:
            db.commit()
        except Exception:
            db.rollback()

    # --- SSE streaming path: keep client alive for the lifetime of the stream ---
    # Check if this is likely an SSE request (Accept header) before connecting.
    # We also detect from the response content-type after the initial response.
    # Strategy: open a streaming connection; if SSE, hand off to _stream() which
    # closes the client in its finally block. The semaphore is released before
    # returning so it doesn't block for the full stream duration (v1 tradeoff).
    async with sem:
        # Probe the response with stream=True so we can branch on content-type.
        client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0))
        try:
            upstream_resp = await client.send(
                client.build_request(
                    request.method, target, content=body, headers=fwd_headers,
                    params=request.query_params,
                ),
                stream=True,
            )
            status_code = upstream_resp.status_code
            content_type = upstream_resp.headers.get("content-type", "")

            if "text/event-stream" in content_type:
                # Semaphore released now; streaming response owns the client lifetime.
                _write_audit(status_code)

                async def _stream():
                    try:
                        async for chunk in upstream_resp.aiter_raw():
                            yield chunk
                    finally:
                        await upstream_resp.aclose()
                        await client.aclose()

                return StreamingResponse(
                    _stream(), status_code=status_code,
                    headers=_forwardable_headers(upstream_resp.headers),
                )

            # Non-SSE: read fully, then close.
            content = await upstream_resp.aread()
            await upstream_resp.aclose()
            await client.aclose()
            _write_audit(status_code)
            return Response(
                content=content, status_code=status_code,
                headers=_forwardable_headers(upstream_resp.headers),
            )
        except Exception:
            await client.aclose()
            _write_audit(status_code)
            raise
