import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import models
from app.main import app as fastapi_app
from app.services import auth_service, litellm_client

GW = "http://gw:4000"


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture
def admin(db):
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def viewer(db):
    role = db.query(models.Role).filter(models.Role.name == "viewer").first()
    if role is None:
        role = models.Role(name="viewer")
        db.add(role)
        db.commit()
        db.refresh(role)
    user = db.query(models.User).filter(models.User.username == "gateway-viewer-test").first()
    if user is None:
        user = models.User(username="gateway-viewer-test", password_hash=auth_service.hash_password("x"), role_id=role.id)
        db.add(user)
        db.commit()
        db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(litellm_client, "_resolve_target", lambda db, gateway_only=False: (GW, "mk", False))


_ROUTES = [
    ("get", "/api/gateway/models/catalog"),
    ("get", "/api/gateway/models"),
    ("post", "/api/gateway/models"),
    ("post", "/api/gateway/models/test"),
    ("patch", "/api/gateway/models/abc"),
    ("delete", "/api/gateway/models/abc"),
]


@pytest.mark.parametrize("method,path", _ROUTES)
def test_viewer_is_forbidden(client, viewer, method, path):
    assert getattr(client, method)(path, headers=viewer).status_code == 403


@pytest.mark.parametrize("method,path", _ROUTES)
def test_anonymous_is_rejected(client, method, path):
    assert getattr(client, method)(path).status_code in (401, 403)


def test_catalog_lists_providers_with_fields(client, admin):
    res = client.get("/api/gateway/models/catalog", headers=admin)
    assert res.status_code == 200
    by_id = {p["id"]: p for p in res.json()["providers"]}
    assert "openai" in by_id and "openai_compatible" in by_id
    assert any(f["key"] == "api_key" and f["secret"] for f in by_id["openai"]["fields"])


def test_list_never_returns_the_key(client, admin, gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": [{
            "model_name": "gpt4o",
            "litellm_params": {"model": "openai/gpt-4o", "api_key": "sk-secret-123"},
            "model_info": {"id": "id-1", "mode": "chat"},
        }]}))
        res = client.get("/api/gateway/models", headers=admin)
    assert res.status_code == 200
    assert "sk-secret-123" not in res.text
    assert res.json()["models"][0]["has_api_key"] is True


def test_create_happy_path_and_validation(client, admin, gateway):
    payload = {"display_name": "gpt4o", "provider": "openai", "model": "gpt-4o",
               "credentials": {"api_key": "sk-secret-123"}, "mode": "chat"}
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        route = r.post("/model/new").mock(return_value=httpx.Response(200, json={"model_id": "id-1"}))
        res = client.post("/api/gateway/models", headers=admin, json=payload)
    assert res.status_code == 200 and res.json() == {"model_id": "id-1", "model_name": "gpt4o"}
    assert json.loads(route.calls.last.request.content)["litellm_params"]["api_key"] == "sk-secret-123"
    assert "sk-secret-123" not in res.text
    bad = client.post("/api/gateway/models", headers=admin, json={**payload, "display_name": "has space"})
    assert bad.status_code == 422
    missing = client.post("/api/gateway/models", headers=admin, json={**payload, "credentials": {}})
    assert missing.status_code == 422


def test_not_installed_is_409_and_down_is_502(client, admin, monkeypatch):
    monkeypatch.setattr(litellm_client, "_resolve_target", lambda db, gateway_only=False: None)
    assert client.get("/api/gateway/models", headers=admin).status_code == 409
    monkeypatch.setattr(litellm_client, "_resolve_target", lambda db, gateway_only=False: (GW, "mk", False))
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(side_effect=httpx.ConnectError("down"))
        assert client.get("/api/gateway/models", headers=admin).status_code == 502


def test_test_edit_delete(client, admin, gateway):
    payload = {"display_name": "gpt4o", "provider": "openai", "model": "gpt-4o",
               "credentials": {"api_key": "sk-secret-123"}}
    with respx.mock(base_url=GW) as r:
        r.post("/health/test_connection").mock(return_value=httpx.Response(200, json={"status": "success"}))
        res = client.post("/api/gateway/models/test", headers=admin, json=payload)
        assert res.status_code == 200 and res.json()["ok"] is True
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": [
            {"model_name": "gpt4o", "litellm_params": {}, "model_info": {"id": "id-1"}}]}))
        upd = r.post("/model/update").mock(return_value=httpx.Response(200, json={}))
        res = client.patch("/api/gateway/models/id-1", headers=admin, json={"limits": {"rpm": 5}})
        assert res.status_code == 200
        import json as _json
        assert _json.loads(upd.calls.last.request.content) == {
            "model_info": {"id": "id-1"}, "litellm_params": {"rpm": 5}}
        r.post("/model/delete").mock(return_value=httpx.Response(200, json={}))
        assert client.delete("/api/gateway/models/id-1", headers=admin).status_code == 204
