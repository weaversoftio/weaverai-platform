import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

import httpx
from fastmcp.exceptions import ToolError

from .config import settings
from .state import auth_state


class NotAuthenticatedError(ToolError):
    pass


class ForbiddenError(ToolError):
    pass


# Per-async-task bearer token override. Set by callers that embed this client
# in-process (e.g. the backend's Platform Assistant, which drives waip-mcp
# tool calls on behalf of many concurrent admin users) so a request carries
# that specific user's live token instead of the single global
# `settings.service_token` / `auth_state.access_token` this module otherwise
# falls back to. A ContextVar (rather than a module-level variable) keeps this
# safe across concurrent asyncio tasks: each task/request gets its own value,
# so one user's token can never leak into another's concurrent tool call.
_bearer_override: ContextVar[str | None] = ContextVar("_bearer_override", default=None)


@contextmanager
def bearer_override(token: str) -> Iterator[None]:
    """Scope every `_auth_headers()` lookup in this `with` block to `token`.

    Existing CLI / service-token / interactive-login callers are unaffected:
    they never call this, so the contextvar stays `None` and `_auth_headers()`
    falls through to the pre-existing global-state logic unchanged.
    """
    reset_token = _bearer_override.set(token)
    try:
        yield
    finally:
        _bearer_override.reset(reset_token)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.base_url,
        verify=settings.verify_tls,
        timeout=settings.request_timeout,
    )


def _auth_headers() -> dict[str, str]:
    override = _bearer_override.get()
    if override:
        return {"Authorization": f"Bearer {override}"}
    if settings.service_token:
        return {"Authorization": f"Bearer {settings.service_token}"}
    if not auth_state.access_token:
        raise NotAuthenticatedError(
            "Not logged in. Call auth_login(username, password) or set WAIP_TOKEN env."
        )
    return {"Authorization": f"Bearer {auth_state.access_token}"}


async def login(username: str, password: str) -> dict:
    async with _client() as c:
        r = await c.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code != 200:
        raise ToolError(f"Login failed ({r.status_code}): {_short(r.text)}")
    data = r.json()
    auth_state.set(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token"),
        role=data.get("role"),
        user=data.get("user"),
        expires_at_epoch=time.time() + int(data.get("expires_in_seconds", 3600)),
    )
    return {"role": data.get("role"), "user": data.get("user"), "expires_in_seconds": data.get("expires_in_seconds")}


async def _refresh() -> bool:
    # Service-token mode: nothing to refresh -- the token is long-lived.
    if settings.service_token:
        return False
    if not auth_state.refresh_token:
        return False
    async with _client() as c:
        r = await c.post("/api/auth/refresh", json={"refresh_token": auth_state.refresh_token})
    if r.status_code != 200:
        return False
    data = r.json()
    auth_state.set(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token"),
        role=data.get("role") or auth_state.role,
        user=data.get("user") or auth_state.user,
        expires_at_epoch=time.time() + int(data.get("expires_in_seconds", 3600)),
    )
    return True


async def logout() -> dict:
    rt = auth_state.refresh_token
    auth_state.clear()
    if not rt:
        return {"success": True}
    async with _client() as c:
        try:
            await c.post("/api/auth/logout", json={"refresh_token": rt})
        except httpx.HTTPError:
            pass
    return {"success": True}


async def request(
    method: str,
    path: str,
    *,
    json: Any = None,
    params: dict | None = None,
    data: dict | None = None,
    files: dict | None = None,
    expect_json: bool = True,
) -> Any:
    """Auth'd request with one transparent refresh on 401.

    When a per-call bearer override is active (see `bearer_override()`), the
    caller already holds a real user's live token — refreshing is not this
    client's responsibility in that mode, and doing so would mutate the
    unrelated global `auth_state`/`settings.service_token` and then retry
    with the override still applied, which is never correct. So the
    refresh-and-retry branch is skipped entirely and the 401 is surfaced as-is.
    """
    headers = _auth_headers()
    async with _client() as c:
        r = await c.request(method, path, headers=headers, json=json, params=params, data=data, files=files)
        if r.status_code == 401 and _bearer_override.get() is None and await _refresh():
            r = await c.request(method, path, headers=_auth_headers(), json=json, params=params, data=data, files=files)
    return _handle(r, expect_json=expect_json)


async def upload(path: str, file_path: str, *, form: dict[str, str] | None = None, file_field: str = "file") -> Any:
    """Multipart upload helper. Streams the file from disk."""
    p = Path(file_path)
    if not p.is_file():
        raise ToolError(f"File not found: {file_path}")
    headers = _auth_headers()
    async with _client() as c:
        with p.open("rb") as fh:
            files = {file_field: (p.name, fh)}
            r = await c.post(path, headers=headers, files=files, data=form or {})
            if r.status_code == 401 and _bearer_override.get() is None and await _refresh():
                fh.seek(0)
                r = await c.post(path, headers=_auth_headers(), files={file_field: (p.name, fh)}, data=form or {})
    return _handle(r, expect_json=True)


def _handle(r: httpx.Response, *, expect_json: bool) -> Any:
    if r.status_code == 401:
        raise NotAuthenticatedError("Token rejected after refresh. Call auth_login again.")
    if r.status_code == 403:
        raise ForbiddenError(f"Forbidden ({r.status_code}): {_short(r.text)} — viewer role cannot perform this action.")
    if r.status_code >= 400:
        raise ToolError(f"HTTP {r.status_code} {r.request.method} {r.request.url.path}: {_short(r.text)}")
    if not expect_json:
        return r.text
    if not r.content:
        return {}
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text}


def _short(s: str, n: int = 400) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def endpoint(method: str, path: str):
    """Tag an MCP tool with the backend (METHOD, path) it wraps.

    Used by scripts/sync_from_openapi.py to compute coverage gaps. Apply
    BEFORE @mcp.tool so FastMCP's wrapper preserves the metadata.
    """
    def deco(fn):
        fn._endpoint = (method.upper(), path)
        return fn
    return deco
