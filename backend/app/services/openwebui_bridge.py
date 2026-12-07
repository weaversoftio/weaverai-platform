"""Bridge the skills catalog into Open WebUI.

Open WebUI has no native Agent Skills concept, so the platform pushes a single
Tool ("weaverai_skills") into it over Open WebUI's REST API. That tool calls
back to /api/skills/agent/* with a viewer-role `wpat_` service token and does
progressive disclosure there.

The consequence worth keeping in mind when changing this: attaching or detaching
a skill writes only a DB row — the tool reads the allowlist live, so it is
pushed once and then only re-pushed when its source changes, the token rotates,
or an admin asks for a sync.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import settings
from app.services import auth_service, registry_credentials_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

DEFAULT_COMPONENT_NAME = "open-webui"
OWUI_SERVICE_PORT = 8080  # Installation/apps/chat/open-webui/values.yaml service.port
TOOL_ID = "weaverai_skills"

TOOL_TEMPLATE = Path(__file__).resolve().parent.parent / "data" / "owui_skills_tool.py.tpl"

_TIMEOUT = httpx.Timeout(connect=3.0, read=20.0, write=10.0, pool=3.0)


class OwuiBridgeError(RuntimeError):
    """Open WebUI responded, but not usefully."""


class OwuiNotInstalled(OwuiBridgeError):
    """No installed Open WebUI component to talk to."""


class OwuiBridgeAuthError(OwuiBridgeError):
    """Missing or rejected Open WebUI API key."""


class OwuiBridgeUnavailable(OwuiBridgeError):
    """Open WebUI could not be reached."""


# --- credentials ----------------------------------------------------------

def encrypt_api_key(plain: str) -> str:
    """Encrypt an Open WebUI API key for storage, reusing the registry Fernet key.

    Raises ValueError with an actionable message when no key is configured —
    REGISTRY_CREDENTIALS_FERNET_KEY is optional in this deployment, so this is a
    400-worthy configuration gap rather than a 500.
    """
    try:
        return registry_credentials_service.encrypt_secret(plain)
    except ValueError as exc:
        raise ValueError(
            "cannot store the Open WebUI API key: REGISTRY_CREDENTIALS_FERNET_KEY is not set "
            "on the backend. Set it (openssl rand -base64 32) and retry."
        ) from exc


def decrypt_api_key(token: str) -> str:
    return registry_credentials_service.decrypt_secret(token)


def ensure_service_token(db: Any, inst: Any) -> str:
    """Mint a fresh viewer-role `wpat_` bound to this instance, revoking the old one.

    Viewer role means the RBAC middleware structurally forbids the tool from
    doing anything but GETs, whatever the tool's code happens to ask for.
    Returns the raw token — held only long enough to push into Open WebUI valves.
    """
    from app import models

    viewer = db.query(models.Role).filter(models.Role.name == "viewer").first()
    if viewer is None:
        raise OwuiBridgeError("the 'viewer' role is missing; cannot mint a bridge token")

    if inst.service_token_id:
        prior = (
            db.query(models.ServiceToken)
            .filter(models.ServiceToken.id == inst.service_token_id)
            .first()
        )
        if prior is not None and prior.revoked_at is None:
            prior.revoked_at = datetime.now(timezone.utc)

    raw = auth_service.generate_service_token()
    st = models.ServiceToken(
        name=f"owui-skills-{inst.name}",
        token_hash=auth_service.hash_token(raw),
        role_id=viewer.id,
    )
    db.add(st)
    db.flush()
    inst.service_token_id = st.id
    db.commit()
    return raw


# --- discovery ------------------------------------------------------------

def owui_components(db: Any) -> list[Any]:
    """Installed Open WebUI components, if any."""
    from app import models

    return (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == DEFAULT_COMPONENT_NAME)
        .filter(models.InfrastructureComponent.status == "installed")
        .all()
    )


def resolve_base_url(db: Any, inst: Any) -> str:
    """In-cluster URL for an instance.

    Uses the Service DNS name rather than the public HTTPRoute hostname: the
    latter round-trips the gateway and often doesn't resolve from the backend pod.
    The chart's Service name is the Helm release name, which is the component name.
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
        raise OwuiNotInstalled(
            f"Open WebUI ('{inst.name}') is not installed; install it or set an explicit base_url"
        )
    namespace = inst.namespace or comp.namespace or get_default_namespace(db)
    return f"http://{inst.name}.{namespace}.svc.cluster.local:{OWUI_SERVICE_PORT}"


def platform_internal_url() -> str:
    return settings.platform_internal_url.rstrip("/")


# --- HTTP ------------------------------------------------------------------

def _headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _translate(exc: Exception, what: str) -> OwuiBridgeError:
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)):
        return OwuiBridgeUnavailable(f"could not reach Open WebUI while {what}: {exc}")
    return OwuiBridgeError(f"Open WebUI request failed while {what}: {exc}")


def _check(resp: httpx.Response, what: str) -> None:
    if resp.status_code in (401, 403):
        raise OwuiBridgeAuthError(
            "Open WebUI rejected the API key — re-enter it in the Skills settings"
        )
    if resp.status_code >= 400:
        body = (resp.text or "")[:500]
        raise OwuiBridgeError(f"Open WebUI returned {resp.status_code} while {what}: {body}")


def _get(base: str, key: str, path: str, what: str) -> Optional[Any]:
    """GET, treating both 404 and a null body as 'absent'."""
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.get(base + path, headers=_headers(key))
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    if resp.status_code == 404:
        return None
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _post(base: str, key: str, path: str, body: dict[str, Any], what: str) -> Any:
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.post(base + path, headers=_headers(key), json=body)
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    _check(resp, what)
    try:
        return resp.json()
    except ValueError:
        return None


def _delete(base: str, key: str, path: str, what: str) -> None:
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.request("DELETE", base + path, headers=_headers(key))
    except httpx.HTTPError as exc:
        raise _translate(exc, what) from exc
    if resp.status_code == 404:
        return
    _check(resp, what)


# --- tool source ----------------------------------------------------------

def render_tool_source() -> str:
    """The tool's Python source. Static — all config travels in valves instead,
    so the bytes (and therefore the hash) are identical across instances."""
    return TOOL_TEMPLATE.read_text(encoding="utf-8")


def tool_source_sha256() -> str:
    return hashlib.sha256(render_tool_source().encode("utf-8")).hexdigest()


def _tool_form(inst: Any, source: str) -> dict[str, Any]:
    return {
        "id": inst.tool_id or TOOL_ID,
        "name": "WeaverAI Skills",
        "content": source,
        "meta": {
            "description": "Discover and load WeaverAI Agent Skills on demand.",
            "manifest": {
                "title": "WeaverAI Skills",
                "author": "WeaverAI Platform",
                "version": "0.1.0",
            },
        },
        # null == available to every Open WebUI user. Newer builds call this
        # field access_grants; see push_tool's retry.
        "access_control": None,
    }


def _api_key(inst: Any) -> str:
    if not inst.api_key_encrypted:
        raise OwuiBridgeAuthError(
            f"no Open WebUI API key configured for '{inst.name}'. Create one in Open WebUI "
            "(Settings -> Account -> API Keys) and save it against this instance."
        )
    try:
        return decrypt_api_key(inst.api_key_encrypted)
    except ValueError as exc:
        raise OwuiBridgeAuthError(str(exc)) from exc


def push_tool(db: Any, inst: Any) -> dict[str, Any]:
    """Create or update the bridge tool in Open WebUI and (re)push its valves."""
    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    source = render_tool_source()
    sha = tool_source_sha256()
    tool_id = inst.tool_id or TOOL_ID
    body = _tool_form(inst, source)

    try:
        # Existence is decided by a live GET rather than local state, so the
        # push still repairs things if someone deleted the tool inside Open WebUI.
        existing = _get(base, key, f"/api/v1/tools/id/{tool_id}", "checking for the skills tool")
        if existing is None:
            try:
                _post(base, key, "/api/v1/tools/create", body, "creating the skills tool")
            except OwuiBridgeError as exc:
                if "422" not in str(exc):
                    raise
                # Older/newer schema: access_grants instead of access_control.
                alt = {k: v for k, v in body.items() if k != "access_control"}
                alt["access_grants"] = None
                _post(base, key, "/api/v1/tools/create", alt, "creating the skills tool")
        elif inst.tool_source_sha256 != sha:
            _post(base, key, f"/api/v1/tools/id/{tool_id}/update", body, "updating the skills tool")

        # Always pushed: the service token may have rotated even when the
        # source is byte-identical.
        _post(
            base,
            key,
            f"/api/v1/tools/id/{tool_id}/valves/update",
            {
                "platform_url": platform_internal_url(),
                "api_token": ensure_service_token(db, inst),
                "request_timeout": 20,
                "max_chars": 60000,
                "verify_tls": True,
            },
            "configuring the skills tool",
        )
    except OwuiBridgeError as exc:
        inst.last_error = str(exc)[:1000]
        db.commit()
        raise

    inst.tool_source_sha256 = sha
    inst.tool_synced_at = datetime.now(timezone.utc)
    inst.last_error = None
    db.commit()
    return {"ok": True, "tool_id": tool_id, "sha256": sha}


def remove_tool(db: Any, inst: Any) -> dict[str, Any]:
    """Delete the bridge tool from Open WebUI and revoke its token."""
    from app import models

    base = resolve_base_url(db, inst)
    key = _api_key(inst)
    tool_id = inst.tool_id or TOOL_ID
    try:
        _delete(base, key, f"/api/v1/tools/id/{tool_id}/delete", "removing the skills tool")
    except OwuiBridgeError as exc:
        inst.last_error = str(exc)[:1000]
        db.commit()
        raise

    if inst.service_token_id:
        st = (
            db.query(models.ServiceToken)
            .filter(models.ServiceToken.id == inst.service_token_id)
            .first()
        )
        if st is not None and st.revoked_at is None:
            st.revoked_at = datetime.now(timezone.utc)

    inst.tool_source_sha256 = None
    inst.tool_synced_at = None
    inst.last_error = None
    db.commit()
    return {"ok": True}


def bootstrap_api_key(db: Any, inst: Any, email: str, password: str) -> str:
    """Sign in to Open WebUI once and mint an API key. Credentials are not stored.

    Convenience only — Open WebUI's first admin isn't known at install time, so
    pasting a key created in its UI is the guaranteed path.
    """
    base = resolve_base_url(db, inst)
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            signin = client.post(
                base + "/api/v1/auths/signin", json={"email": email, "password": password}
            )
            if signin.status_code in (400, 401, 403):
                raise OwuiBridgeAuthError("Open WebUI rejected those admin credentials")
            _check(signin, "signing in to Open WebUI")
            jwt = (signin.json() or {}).get("token")
            if not jwt:
                raise OwuiBridgeError("Open WebUI sign-in returned no token")

            minted = client.post(
                base + "/api/v1/auths/api_key",
                headers={"Authorization": f"Bearer {jwt}"},
            )
            _check(minted, "creating an Open WebUI API key")
            api_key = (minted.json() or {}).get("api_key")
    except httpx.HTTPError as exc:
        raise _translate(exc, "bootstrapping an Open WebUI API key") from exc

    if not api_key:
        raise OwuiBridgeError(
            "Open WebUI did not return an API key; check that ENABLE_API_KEY is on"
        )
    return str(api_key)
