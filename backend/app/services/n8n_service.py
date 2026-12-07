"""Bridge n8n workflow/execution management into the Platform Assistant.

n8n has no equivalent of Open WebUI's admin-bootstrap flow: its public
`/api/v1/*` surface requires an API key on every call, and there is no safe
"sign in once and mint a key" path (n8n's internal UI-only auth routes are
undocumented and version-fragile -- don't build against those, unlike
`openwebui_bridge.bootstrap_api_key`). A human must create a personal API key
in n8n's own UI (Settings -> API) and paste it into the instance settings
here.

Mirrors `openwebui_bridge.py`'s shape (encrypt/decrypt, resolve_base_url,
exception hierarchy, thin HTTP helpers) but:
  - auth header is `X-N8N-API-KEY: <key>`, not `Authorization: Bearer`
  - list endpoints return `{"data": [...], "nextCursor": ...}` cursor
    pagination that callers here always fully drain, capped at 500 items or
    10 pages (whichever hits first), so an LLM-facing "list" tool never
    silently truncates past page 1
  - n8n's separate `/credentials` API is intentionally never wrapped here --
    it returns secret-shaped data and must never become a tool
  - triggering a workflow run (n8n's separate webhook URL space, not
    `/api/v1`) is intentionally out of scope
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from app.services import registry_credentials_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

DEFAULT_COMPONENT_NAME = "n8n"
N8N_SERVICE_PORT = 5678  # Installation/apps/automation/n8n/values.yaml service.port
API_BASE_PATH = "/api/v1"

_TIMEOUT = httpx.Timeout(connect=3.0, read=20.0, write=10.0, pool=3.0)

# Hard cap on cursor-pagination draining -- whichever limit hits first. Large
# enough that a well-behaved n8n instance never truncates in practice, small
# enough that a misbehaving/looping cursor can't hang a request forever.
_DRAIN_MAX_ITEMS = 500
_DRAIN_MAX_PAGES = 10


class N8nBridgeError(RuntimeError):
    """n8n responded, but not usefully."""


class N8nNotInstalled(N8nBridgeError):
    """No installed n8n component to talk to."""


class N8nBridgeAuthError(N8nBridgeError):
    """Missing or rejected n8n API key."""


class N8nBridgeUnavailable(N8nBridgeError):
    """n8n could not be reached."""


# --- credentials ------------------------------------------------------------

def encrypt_api_key(plain: str) -> str:
    """Encrypt an n8n API key for storage, reusing the registry Fernet key.

    Raises ValueError with an actionable message when no key is configured --
    REGISTRY_CREDENTIALS_FERNET_KEY is optional in this deployment, so this is
    a 400-worthy configuration gap rather than a 500.
    """
    try:
        return registry_credentials_service.encrypt_secret(plain)
    except ValueError as exc:
        raise ValueError(
            "cannot store the n8n API key: REGISTRY_CREDENTIALS_FERNET_KEY is not set "
            "on the backend. Set it (openssl rand -base64 32) and retry."
        ) from exc


def decrypt_api_key(token: str) -> str:
    return registry_credentials_service.decrypt_secret(token)


# --- discovery ---------------------------------------------------------------

def resolve_base_url(db: Any, inst: Any) -> str:
    """In-cluster URL for an n8n instance.

    Uses the Service DNS name rather than the public HTTPRoute hostname: the
    latter round-trips the gateway and often doesn't resolve from the backend
    pod. Mirrors `openwebui_bridge.resolve_base_url` exactly: override
    `base_url` field wins, else derive from the matching installed
    `InfrastructureComponent` row.
    """
    if inst.base_url:
        return str(inst.base_url).rstrip("/")

    from app import models

    comp = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == inst.name)
        .filter(models.InfrastructureComponent.status == "installed")
        .first()
    )
    if comp is None:
        raise N8nNotInstalled(
            f"n8n ('{inst.name}') is not installed; install it or set an explicit base_url"
        )
    namespace = inst.namespace or comp.namespace or get_default_namespace(db)
    return f"http://{inst.name}.{namespace}.svc.cluster.local:{N8N_SERVICE_PORT}"


def _api_key(inst: Any) -> str:
    if not inst.api_key_encrypted:
        raise N8nBridgeAuthError(
            f"no n8n API key configured for '{inst.name}'. Create one in n8n "
            "(Settings -> API) and save it against this instance."
        )
    try:
        return decrypt_api_key(inst.api_key_encrypted)
    except ValueError as exc:
        raise N8nBridgeAuthError(str(exc)) from exc


# --- HTTP ---------------------------------------------------------------------

def _headers(key: str) -> dict[str, str]:
    return {"X-N8N-API-KEY": key, "Content-Type": "application/json"}


def _translate(exc: Exception, what: str) -> N8nBridgeError:
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)):
        return N8nBridgeUnavailable(f"could not reach n8n while {what}: {exc}")
    return N8nBridgeError(f"n8n request failed while {what}: {exc}")


def _check(resp: httpx.Response, what: str) -> None:
    if resp.status_code in (401, 403):
        raise N8nBridgeAuthError(
            "n8n rejected the API key — re-enter it in the n8n instance settings"
        )
    if resp.status_code >= 400:
        body = (resp.text or "")[:500]
        raise N8nBridgeError(f"n8n returned {resp.status_code} while {what}: {body}")


def _get(base: str, key: str, path: str, what: str, params: Optional[dict[str, Any]] = None) -> Any:
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.get(base + API_BASE_PATH + path, headers=_headers(key), params=params)
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    if resp.status_code == 404:
        return None
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _post(base: str, key: str, path: str, body: Optional[dict[str, Any]], what: str) -> Any:
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.post(base + API_BASE_PATH + path, headers=_headers(key), json=body)
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _put(base: str, key: str, path: str, body: dict[str, Any], what: str) -> Any:
    # NOTE: n8n's public API uses PUT (not PATCH) for full-workflow update as
    # of the versions this was written against -- verify against a live
    # instance's pinned tag (Installation/apps/automation/n8n/values.yaml)
    # before relying on this in a new n8n major version.
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.put(base + API_BASE_PATH + path, headers=_headers(key), json=body)
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _delete(base: str, key: str, path: str, what: str) -> Any:
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.request("DELETE", base + API_BASE_PATH + path, headers=_headers(key))
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    if resp.status_code == 404:
        return None
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _drain(
    base: str, key: str, path: str, what: str, params: Optional[dict[str, Any]] = None
) -> list[dict[str, Any]]:
    """Fully drain n8n's `{"data": [...], "nextCursor": ...}` cursor pagination.

    Stops at whichever of _DRAIN_MAX_ITEMS/_DRAIN_MAX_PAGES hits first, logging
    (rather than silently truncating) if the cap is what stopped the drain.
    """
    items: list[dict[str, Any]] = []
    cursor: Optional[str] = None
    pages = 0
    query = dict(params or {})

    while True:
        if cursor:
            query["cursor"] = cursor
        payload = _get(base, key, path, what, params=query) or {}
        page_items = payload.get("data") or []
        items.extend(page_items)
        pages += 1
        cursor = payload.get("nextCursor")

        if not cursor:
            break
        if len(items) >= _DRAIN_MAX_ITEMS:
            logger.warning(
                "n8n pagination drain for %s hit the %d-item cap with more pages remaining "
                "(nextCursor still set) -- results are truncated",
                what, _DRAIN_MAX_ITEMS,
            )
            break
        if pages >= _DRAIN_MAX_PAGES:
            logger.warning(
                "n8n pagination drain for %s hit the %d-page cap with more pages remaining "
                "(nextCursor still set) -- results are truncated",
                what, _DRAIN_MAX_PAGES,
            )
            break

    return items[:_DRAIN_MAX_ITEMS]


# --- workflows -----------------------------------------------------------------

def list_workflows(
    db: Any, inst: Any, *, active: Optional[bool] = None, tags: Optional[str] = None
) -> list[dict[str, Any]]:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    params: dict[str, Any] = {}
    if active is not None:
        params["active"] = "true" if active else "false"
    if tags:
        params["tags"] = tags
    return _drain(base, key, "/workflows", "listing workflows", params=params)


def get_workflow(db: Any, inst: Any, workflow_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _get(base, key, f"/workflows/{workflow_id}", f"fetching workflow {workflow_id}")


def create_workflow(db: Any, inst: Any, payload: dict[str, Any]) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _post(base, key, "/workflows", payload, "creating a workflow")


def update_workflow(db: Any, inst: Any, workflow_id: str, payload: dict[str, Any]) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _put(base, key, f"/workflows/{workflow_id}", payload, f"updating workflow {workflow_id}")


def delete_workflow(db: Any, inst: Any, workflow_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _delete(base, key, f"/workflows/{workflow_id}", f"deleting workflow {workflow_id}")


def activate_workflow(db: Any, inst: Any, workflow_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _post(base, key, f"/workflows/{workflow_id}/activate", None, f"activating workflow {workflow_id}")


def deactivate_workflow(db: Any, inst: Any, workflow_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _post(base, key, f"/workflows/{workflow_id}/deactivate", None, f"deactivating workflow {workflow_id}")


# --- executions ----------------------------------------------------------------

def list_executions(db: Any, inst: Any, *, workflow_id: Optional[str] = None) -> list[dict[str, Any]]:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    params: dict[str, Any] = {}
    if workflow_id:
        params["workflowId"] = workflow_id
    return _drain(base, key, "/executions", "listing executions", params=params)


def get_execution(db: Any, inst: Any, execution_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _get(base, key, f"/executions/{execution_id}", f"fetching execution {execution_id}")


def delete_execution(db: Any, inst: Any, execution_id: str) -> Any:
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    return _delete(base, key, f"/executions/{execution_id}", f"deleting execution {execution_id}")
