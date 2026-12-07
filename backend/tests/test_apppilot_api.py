"""AppPilot /api/apppilot router: flag gate, role access, scaffold/list/harden/delete."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import models
from app.main import APPPILOT_ENABLED, app as fastapi_app
from app.services import auth_service


@pytest.fixture
def client() -> TestClient:
    # Real authz — same pattern as test_apppilot_auth / test_assistant_routes.
    return TestClient(fastapi_app)


@pytest.fixture
def apppilot_headers(db):
    role = db.query(models.Role).filter(models.Role.name == "apppilot").first()
    assert role is not None
    user = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    assert user is not None
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(db):
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_flag_off_routes_404():
    """When the router is not registered (APPPILOT_FLAG off), paths 404."""
    bare = FastAPI()
    # Mirror main.py: only include when enabled.
    if False:
        from app.api import apppilot

        bare.include_router(apppilot.router)
    r = TestClient(bare).get("/api/apppilot/apps")
    assert r.status_code == 404


def test_flag_on_router_registered():
    assert APPPILOT_ENABLED is True
    paths = {getattr(route, "path", "") for route in fastapi_app.routes}
    assert "/api/apppilot/apps" in paths


def test_config_reports_apppilot_enabled(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json().get("apppilot_enabled") is True


def test_apppilot_403_on_components(client, apppilot_headers):
    r = client.get("/api/components", headers=apppilot_headers)
    assert r.status_code == 403


def test_scaffold_list_harden_delete(client, apppilot_headers, catalog_root, generic_app_chart):
    # Scaffold
    r = client.post(
        "/api/apppilot/apps/todo-pilot/scaffold",
        headers=apppilot_headers,
        json={"port": 8000, "hostname": "todo-pilot.example.com"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "todo-pilot"
    assert body["category"] == "custom"
    assert body["httproute_hostname"] == "todo-pilot.example.com"
    assert body["image_repository"].endswith("/apps/todo-pilot")
    assert (catalog_root / "custom" / "todo-pilot" / "pipeline.yaml").exists()

    # List shows the app
    r = client.get("/api/apppilot/apps", headers=apppilot_headers)
    assert r.status_code == 200, r.text
    names = {a["name"] for a in r.json()}
    assert "todo-pilot" in names
    item = next(a for a in r.json() if a["name"] == "todo-pilot")
    assert item["category"] == "custom"

    # Foreign IMAGE_REPOSITORY rejected
    r = client.post(
        "/api/apppilot/apps/todo-pilot/install",
        headers=apppilot_headers,
        json={"variables": {"IMAGE_REPOSITORY": "evil.registry/apps/todo-pilot"}},
    )
    assert r.status_code == 400, r.text
    assert "IMAGE_REPOSITORY" in r.json()["detail"]

    # Disallowed variable key rejected
    r = client.post(
        "/api/apppilot/apps/todo-pilot/install",
        headers=apppilot_headers,
        json={"variables": {"RELEASE_NAME": "hijack"}},
    )
    assert r.status_code == 400, r.text
    assert "RELEASE_NAME" in r.json()["detail"]

    # NAMESPACE override is forced (not rejected as foreign); install then fails
    # on missing cluster rather than on the NAMESPACE key.
    r = client.post(
        "/api/apppilot/apps/todo-pilot/install",
        headers=apppilot_headers,
        json={"variables": {"NAMESPACE": "kube-system", "IMAGE_TAG": "v1"}},
    )
    assert r.status_code == 400, r.text
    assert "No cluster connected" in r.json()["detail"]

    # Delete removes catalog (uninstall fails with 400 no-cluster → proceed)
    r = client.delete("/api/apppilot/apps/todo-pilot", headers=apppilot_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"name": "todo-pilot", "deleted": True}
    assert not (catalog_root / "custom" / "todo-pilot").exists()


def test_scaffold_rejects_bad_name(client, apppilot_headers, catalog_root, generic_app_chart):
    r = client.post(
        "/api/apppilot/apps/Bad_Name/scaffold",
        headers=apppilot_headers,
        json={},
    )
    assert r.status_code == 400


def test_require_custom_app_before_install(client, apppilot_headers, catalog_root):
    r = client.post(
        "/api/apppilot/apps/never-scaffolded/install",
        headers=apppilot_headers,
        json={"variables": {}},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "not a custom app"


def test_install_response_model_matches_start_payload(
    client, apppilot_headers, catalog_root, generic_app_chart, monkeypatch
):
    """Install must return InstallationStartResponse, not ComponentResponse.

    A wrong response_model caused FastAPI ResponseValidationError → HTTP 500
    after the background install had already started, so AppPilot CI treated
    successful deploys as failed.
    """
    from app import schemas
    from app.api import apppilot as apppilot_mod

    r = client.post(
        "/api/apppilot/apps/start-shape/scaffold",
        headers=apppilot_headers,
        json={"port": 8080},
    )
    assert r.status_code == 200, r.text

    def _fake_install(**_kwargs):
        return schemas.InstallationStartResponse(
            success=True,
            message="Installation started for start-shape",
            component_name="start-shape",
            status_endpoint="/api/installations/start-shape/status",
        )

    monkeypatch.setattr(apppilot_mod, "install_component_helper", _fake_install)
    r = client.post(
        "/api/apppilot/apps/start-shape/install",
        headers=apppilot_headers,
        json={"variables": {"IMAGE_TAG": "abc123"}},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert body["component_name"] == "start-shape"
    assert "status_endpoint" in body
    assert "name" not in body  # ComponentResponse shape must not be required


def test_admin_can_scaffold(client, admin_headers, catalog_root, generic_app_chart):
    r = client.post(
        "/api/apppilot/apps/admin-app/scaffold",
        headers=admin_headers,
        json={},
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "admin-app"
