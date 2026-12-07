"""Add / test / edit / delete models on the platform's LiteLLM gateway.

Secrets pass through here once (browser -> backend -> LiteLLM). They are never
stored, logged or returned; upstream error text is scrubbed of submitted values.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional

import httpx
from sqlalchemy.orm import Session

from app import schemas
from app.services import litellm_client
from app.services.gateway_catalog import PROVIDERS

logger = logging.getLogger(__name__)

SECRET_KEYS = frozenset({"api_key", "aws_access_key_id", "aws_secret_access_key", "vertex_credentials"})
LIMIT_KEYS = ("max_budget", "budget_duration", "rpm", "tpm")
_ALL_CREDENTIAL_KEYS = frozenset(f.key for spec in PROVIDERS.values() for f in spec.fields)


class GatewayError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def scrub(text: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if not secret or len(secret) < 4:
            continue
        # Upstream errors may echo a secret JSON-escaped (multi-line JSON credentials).
        escaped = json.dumps(secret)[1:-1]
        variants = {secret, escaped, json.dumps(escaped)[1:-1]}
        for v in sorted(variants, key=len, reverse=True):
            text = text.replace(v, "***")
    return text


def _secrets_of(credentials: Optional[Dict[str, str]]) -> List[str]:
    return [v.strip() for k, v in (credentials or {}).items() if k in SECRET_KEYS and isinstance(v, str) and v.strip()]


def _clean(credentials: Optional[Dict[str, str]]) -> Dict[str, str]:
    return {k: v.strip() for k, v in (credentials or {}).items() if isinstance(v, str) and v.strip()}


def _limit_values(limits: Dict[str, Any]) -> Dict[str, Any]:
    return {k: limits[k] for k in LIMIT_KEYS if limits.get(k) is not None}


def _check_budget_rule(out: Dict[str, Any], existing_budget: Any = None) -> None:
    if "budget_duration" in out and "max_budget" not in out and existing_budget is None:
        raise GatewayError(422, "A budget period needs a budget amount")


def _limit_params(limits: Dict[str, Any]) -> Dict[str, Any]:
    out = _limit_values(limits)
    _check_budget_rule(out)
    return out


def build_litellm_params(
    provider_id: str, model: str, credentials: Dict[str, str], limits: Dict[str, Any]
) -> Dict[str, Any]:
    spec = PROVIDERS.get(provider_id)
    if spec is None:
        raise GatewayError(422, f"Unknown provider '{provider_id}'")
    allowed = {f.key for f in spec.fields}
    unknown = sorted(set(credentials) - allowed)
    if unknown:
        raise GatewayError(422, f"Unexpected field(s) for {spec.label}: {', '.join(unknown)}")
    clean = _clean(credentials)
    missing = [f.label for f in spec.fields if f.required and f.key not in clean]
    if missing:
        raise GatewayError(422, f"Missing required field(s): {', '.join(missing)}")
    model_id = (model or "").strip()
    if not model_id:
        raise GatewayError(422, "Model id is required")
    params: Dict[str, Any] = {"model": f"{spec.litellm_prefix}/{model_id}"}
    params.update(clean)
    params.update(_limit_params(limits))
    return params


def entry_from_litellm(e: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(e, dict) or not e.get("model_name"):
        return None
    params = e.get("litellm_params") or {}
    info = e.get("model_info") or {}
    backing = params.get("model")
    provider = info.get("litellm_provider") or (
        backing.split("/", 1)[0] if isinstance(backing, str) and "/" in backing else None
    )

    def _s(v: Any) -> Optional[str]:
        return v if isinstance(v, str) else None

    return {
        "model_id": _s(info.get("id")),
        "model_name": str(e["model_name"]),
        "provider": _s(provider),
        "backing_model": _s(backing),
        "api_base": _s(params.get("api_base")),
        "mode": _s(info.get("mode")),
        "max_budget": params.get("max_budget"),
        "budget_duration": _s(params.get("budget_duration")),
        "rpm": params.get("rpm"),
        "tpm": params.get("tpm"),
        "has_api_key": any(params.get(k) for k in SECRET_KEYS),
        "db_model": info.get("db_model") if isinstance(info.get("db_model"), bool) else None,
    }


async def _call(
    db: Session, method: str, path: str, *, json_body: Optional[dict] = None, secrets: Iterable[str] = ()
) -> httpx.Response:
    target = litellm_client._resolve_target(db, gateway_only=True)
    if target is None:
        raise GatewayError(409, "The LiteLLM gateway is not installed")
    base_url, key, _ = target
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            return await client.request(method, f"{base_url}{path}", json=json_body, headers=headers)
    except httpx.HTTPError as e:
        raise GatewayError(502, scrub(f"LiteLLM gateway unreachable: {e}", secrets)) from e


def _upstream_error(resp: httpx.Response, secrets: Iterable[str]) -> GatewayError:
    detail = scrub(resp.text.strip()[:500] or f"HTTP {resp.status_code}", secrets)
    if resp.status_code == 404:
        return GatewayError(404, f"Not found on the gateway: {detail}")
    if resp.status_code >= 500:
        return GatewayError(502, f"LiteLLM gateway error: {detail}")
    return GatewayError(422, f"LiteLLM rejected the request: {detail}")


def _json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


async def list_entries(db: Session) -> List[Dict[str, Any]]:
    target = litellm_client._resolve_target(db, gateway_only=True)
    if target is None:
        raise GatewayError(409, "The LiteLLM gateway is not installed")
    entries = await litellm_client.list_models(db, gateway_only=True)
    if entries is None:
        raise GatewayError(502, "The LiteLLM gateway is unavailable")
    out = [entry_from_litellm(e) for e in entries]
    return [e for e in out if e is not None]


async def create_model(db: Session, payload: schemas.GatewayModelCreate) -> Dict[str, Any]:
    secrets = _secrets_of(payload.credentials)
    params = build_litellm_params(payload.provider, payload.model, payload.credentials, payload.limits.model_dump())
    existing = await list_entries(db)
    if any(x["model_name"] == payload.display_name for x in existing):
        raise GatewayError(409, f"A gateway model named '{payload.display_name}' already exists")
    body = {
        "model_name": payload.display_name,
        "litellm_params": params,
        "model_info": {"mode": payload.mode} if payload.mode else {},
    }
    resp = await _call(db, "POST", "/model/new", json_body=body, secrets=secrets)
    if resp.status_code >= 400:
        raise _upstream_error(resp, secrets)
    data = _json(resp)
    model_id = None
    if isinstance(data, dict):
        model_id = data.get("model_id") or (data.get("model_info") or {}).get("id")
    return {"model_id": model_id if isinstance(model_id, str) else None, "model_name": payload.display_name}


async def check_connection(db: Session, payload: schemas.GatewayModelCreate) -> Dict[str, Any]:
    secrets = _secrets_of(payload.credentials)
    params = build_litellm_params(payload.provider, payload.model, payload.credentials, payload.limits.model_dump())
    # Limits are validated above but are not connection parameters.
    test_params = {k: v for k, v in params.items() if k not in LIMIT_KEYS}
    resp = await _call(
        db, "POST", "/health/test_connection",
        json_body={"litellm_params": test_params, "mode": payload.mode or "chat"}, secrets=secrets,
    )
    if resp.status_code in (404, 405):
        return {"ok": None, "message": "This gateway version cannot test connections. Add the model and try a request."}
    if resp.status_code >= 400:
        raise _upstream_error(resp, secrets)
    data = _json(resp)
    if isinstance(data, dict) and data.get("status") == "error":
        detail = data.get("message") or data.get("error") or data.get("result") or "Connection failed"
        return {"ok": False, "message": scrub(str(detail)[:500], secrets)}
    result = data.get("result") if isinstance(data, dict) else None
    if isinstance(result, dict) and result.get("error"):
        return {"ok": False, "message": scrub(str(result["error"])[:500], secrets)}
    return {"ok": True, "message": "Connection successful"}


async def update_model(db: Session, model_id: str, payload: schemas.GatewayModelUpdate) -> Dict[str, Any]:
    secrets = _secrets_of(payload.credentials)
    unknown = sorted(set(payload.credentials or {}) - _ALL_CREDENTIAL_KEYS)
    if unknown:
        raise GatewayError(422, f"Unexpected field(s): {', '.join(unknown)}")
    limit_values = _limit_values(payload.limits.model_dump()) if payload.limits is not None else {}
    existing = await list_entries(db)
    current = next((x for x in existing if x["model_id"] == model_id), None)
    if current is None:
        raise GatewayError(404, "Gateway model not found")
    # A period alone is fine when the stored model already has a budget.
    _check_budget_rule(limit_values, current.get("max_budget"))
    params: Dict[str, Any] = dict(_clean(payload.credentials))
    params.update(limit_values)
    if not params:
        return {"model_id": model_id, "model_name": current["model_name"]}
    body = {"model_info": {"id": model_id}, "litellm_params": params}
    resp = await _call(db, "POST", "/model/update", json_body=body, secrets=secrets)
    if resp.status_code >= 400:
        raise _upstream_error(resp, secrets)
    return {"model_id": model_id, "model_name": current["model_name"]}


async def delete_model(db: Session, model_id: str) -> None:
    resp = await _call(db, "POST", "/model/delete", json_body={"id": model_id})
    if resp.status_code >= 400:
        raise _upstream_error(resp, ())
