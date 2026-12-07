"""Tests for the Open WebUI bridge: tool push idempotency, error translation, token binding."""
from __future__ import annotations

import ast
import functools

import httpx
import pytest

from app import models
from app.services import openwebui_bridge as bridge


@pytest.fixture
def instance(db_session, monkeypatch):
    """An Open WebUI instance with an explicit base_url and a stored API key."""
    monkeypatch.setattr(bridge, "encrypt_api_key", lambda s: f"enc:{s}")
    monkeypatch.setattr(bridge, "decrypt_api_key", lambda s: s.removeprefix("enc:"))

    if db_session.query(models.Role).filter(models.Role.name == "viewer").first() is None:
        db_session.add(models.Role(name="viewer"))
        db_session.commit()

    inst = models.OwuiInstance(
        name="open-webui",
        base_url="http://owui.test:8080",
        api_key_encrypted="enc:sk-test",
        tool_id="weaverai_skills",
    )
    db_session.add(inst)
    db_session.commit()
    return inst


def mock_owui(monkeypatch, handler):
    """Route every httpx.Client the bridge builds through a MockTransport."""
    calls: list[tuple[str, str]] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return handler(request)

    real_client = httpx.Client

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(bridge.httpx, "Client", factory)
    return calls


def _ok(payload=None, status=200):
    return httpx.Response(status, json=payload if payload is not None else {"ok": True})


# --- push_tool ------------------------------------------------------------

def test_push_creates_tool_when_absent(db_session, instance, monkeypatch):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(404)
        return _ok()

    calls = mock_owui(monkeypatch, handler)
    result = bridge.push_tool(db_session, instance)

    assert result["ok"] is True
    paths = [p for _, p in calls]
    assert "/api/v1/tools/id/weaverai_skills" in paths
    assert "/api/v1/tools/create" in paths
    assert "/api/v1/tools/id/weaverai_skills/valves/update" in paths
    assert "/api/v1/tools/id/weaverai_skills/update" not in paths

    db_session.refresh(instance)
    assert instance.tool_source_sha256 == bridge.tool_source_sha256()
    assert instance.tool_synced_at is not None
    assert instance.last_error is None


def test_push_updates_tool_when_source_changed(db_session, instance, monkeypatch):
    instance.tool_source_sha256 = "stale-hash"
    db_session.commit()

    calls = mock_owui(monkeypatch, lambda r: _ok({"id": "weaverai_skills"}))
    bridge.push_tool(db_session, instance)

    paths = [p for _, p in calls]
    assert "/api/v1/tools/id/weaverai_skills/update" in paths
    assert "/api/v1/tools/create" not in paths


def test_push_skips_update_when_source_unchanged_but_still_pushes_valves(
    db_session, instance, monkeypatch
):
    """The token may have rotated even when the source is byte-identical."""
    instance.tool_source_sha256 = bridge.tool_source_sha256()
    db_session.commit()

    calls = mock_owui(monkeypatch, lambda r: _ok({"id": "weaverai_skills"}))
    bridge.push_tool(db_session, instance)

    paths = [p for _, p in calls]
    assert "/api/v1/tools/id/weaverai_skills/update" not in paths
    assert "/api/v1/tools/id/weaverai_skills/valves/update" in paths


def test_push_recreates_tool_deleted_inside_openwebui(db_session, instance, monkeypatch):
    """Existence comes from a live GET, not from our own sync state."""
    instance.tool_source_sha256 = bridge.tool_source_sha256()
    instance.tool_synced_at = None
    db_session.commit()

    def handler(request):
        if request.method == "GET":
            return httpx.Response(404)
        return _ok()

    calls = mock_owui(monkeypatch, handler)
    bridge.push_tool(db_session, instance)
    assert "/api/v1/tools/create" in [p for _, p in calls]


def test_push_falls_back_to_access_grants_on_422(db_session, instance, monkeypatch):
    """Newer Open WebUI builds renamed access_control -> access_grants."""
    seen_bodies = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(404)
        if request.url.path == "/api/v1/tools/create":
            import json

            body = json.loads(request.content)
            seen_bodies.append(body)
            if "access_control" in body:
                return httpx.Response(422, json={"detail": "unknown field access_control"})
        return _ok()

    mock_owui(monkeypatch, handler)
    bridge.push_tool(db_session, instance)

    assert len(seen_bodies) == 2
    assert "access_control" in seen_bodies[0]
    assert "access_grants" in seen_bodies[1] and "access_control" not in seen_bodies[1]


def test_push_mints_and_binds_a_viewer_token(db_session, instance, monkeypatch):
    import json

    valves = {}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(404)
        if request.url.path.endswith("/valves/update"):
            valves.update(json.loads(request.content))
        return _ok()

    mock_owui(monkeypatch, handler)
    bridge.push_tool(db_session, instance)

    assert valves["api_token"].startswith("wpat_")
    db_session.refresh(instance)
    st = (
        db_session.query(models.ServiceToken)
        .filter(models.ServiceToken.id == instance.service_token_id)
        .first()
    )
    viewer = db_session.query(models.Role).filter(models.Role.name == "viewer").first()
    assert st is not None and st.role_id == viewer.id
    assert st.revoked_at is None


def test_resync_revokes_the_previous_token(db_session, instance, monkeypatch):
    mock_owui(monkeypatch, lambda r: httpx.Response(404) if r.method == "GET" else _ok())
    bridge.push_tool(db_session, instance)
    first_id = instance.service_token_id

    bridge.push_tool(db_session, instance)
    db_session.refresh(instance)
    assert instance.service_token_id != first_id

    old = db_session.query(models.ServiceToken).filter(models.ServiceToken.id == first_id).first()
    assert old.revoked_at is not None


# --- error translation ----------------------------------------------------

def test_auth_error_is_translated_and_persisted(db_session, instance, monkeypatch):
    mock_owui(monkeypatch, lambda r: httpx.Response(401, json={"detail": "nope"}))
    with pytest.raises(bridge.OwuiBridgeAuthError, match="re-enter it"):
        bridge.push_tool(db_session, instance)

    db_session.refresh(instance)
    assert instance.last_error
    assert instance.tool_synced_at is None


def test_connect_error_becomes_unavailable(db_session, instance, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("no route to host", request=request)

    mock_owui(monkeypatch, handler)
    with pytest.raises(bridge.OwuiBridgeUnavailable, match="could not reach"):
        bridge.push_tool(db_session, instance)


def test_server_error_truncates_upstream_body(db_session, instance, monkeypatch):
    mock_owui(monkeypatch, lambda r: httpx.Response(500, text="x" * 5000))
    with pytest.raises(bridge.OwuiBridgeError) as exc:
        bridge.push_tool(db_session, instance)
    assert len(str(exc.value)) < 1000


def test_missing_api_key_is_an_auth_error(db_session, instance):
    instance.api_key_encrypted = None
    with pytest.raises(bridge.OwuiBridgeAuthError, match="no Open WebUI API key"):
        bridge.push_tool(db_session, instance)


def test_missing_component_raises_not_installed(db_session, monkeypatch):
    monkeypatch.setattr(bridge, "decrypt_api_key", lambda s: "sk-test")
    inst = models.OwuiInstance(name="open-webui", api_key_encrypted="enc:sk-test")
    db_session.add(inst)
    db_session.commit()
    with pytest.raises(bridge.OwuiNotInstalled, match="not installed"):
        bridge.resolve_base_url(db_session, inst)


def test_encrypt_api_key_explains_missing_fernet_key(monkeypatch):
    from app.services import registry_credentials_service

    monkeypatch.setattr(registry_credentials_service, "_fernet", lambda: None)
    with pytest.raises(ValueError, match="REGISTRY_CREDENTIALS_FERNET_KEY"):
        bridge.encrypt_api_key("sk-test")


# --- base URL discovery ---------------------------------------------------

def test_base_url_from_component_row(db_session):
    db_session.add(
        models.InfrastructureComponent(
            name="open-webui", version="14.6.0", status="installed", namespace="chat"
        )
    )
    inst = models.OwuiInstance(name="open-webui")
    db_session.add(inst)
    db_session.commit()
    assert (
        bridge.resolve_base_url(db_session, inst)
        == "http://open-webui.chat.svc.cluster.local:8080"
    )


def test_explicit_base_url_wins(db_session):
    inst = models.OwuiInstance(name="open-webui", base_url="https://owui.example.com/")
    db_session.add(inst)
    db_session.commit()
    assert bridge.resolve_base_url(db_session, inst) == "https://owui.example.com"


# --- remove_tool ----------------------------------------------------------

def test_remove_tool_deletes_and_revokes(db_session, instance, monkeypatch):
    # One mock for both phases: re-patching mid-test would nest the factories
    # and record later calls against the earlier list.
    calls = mock_owui(
        monkeypatch, lambda r: httpx.Response(404) if r.method == "GET" else _ok()
    )
    bridge.push_tool(db_session, instance)
    token_id = instance.service_token_id

    bridge.remove_tool(db_session, instance)

    assert ("DELETE", "/api/v1/tools/id/weaverai_skills/delete") in calls
    db_session.refresh(instance)
    assert instance.tool_synced_at is None
    st = db_session.query(models.ServiceToken).filter(models.ServiceToken.id == token_id).first()
    assert st.revoked_at is not None


def test_remove_tool_tolerates_already_absent(db_session, instance, monkeypatch):
    mock_owui(monkeypatch, lambda r: httpx.Response(404))
    assert bridge.remove_tool(db_session, instance)["ok"] is True


# --- the generated tool source -------------------------------------------

def test_tool_template_is_valid_python():
    compile(bridge.render_tool_source(), "owui_skills_tool.py", "exec")


def test_tool_template_shape():
    """Open WebUI builds the model-facing schema from hints + docstrings, and
    exposes every non-underscore method as a tool — so both must be right."""
    tree = ast.parse(bridge.render_tool_source())
    tools_cls = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Tools"
    )
    assert any(
        isinstance(n, ast.ClassDef) and n.name == "Valves" for n in tools_cls.body
    ), "Valves is how the platform injects the URL and token"

    public = [
        n
        for n in tools_cls.body
        if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")
    ]
    assert {m.name for m in public} == {"list_skills", "load_skill", "read_skill_file"}

    for method in public:
        assert ast.get_docstring(method), f"{method.name} needs a model-facing docstring"
        assert method.returns is not None, f"{method.name} needs a return annotation"
        for arg in method.args.args[1:]:
            assert arg.annotation is not None, f"{method.name}.{arg.arg} needs a type hint"
        doc = ast.get_docstring(method) or ""
        for arg in method.args.args[1:]:
            assert f":param {arg.arg}:" in doc, f"{method.name} must document {arg.arg}"


def test_tool_source_hash_is_stable():
    assert bridge.tool_source_sha256() == bridge.tool_source_sha256()
