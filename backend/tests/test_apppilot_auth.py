"""AppPilot auth foundation: seed, deny-by-default authz, service-token allowlist, svc-* protection."""
import pytest
from fastapi.testclient import TestClient

from app import models
from app.main import app as fastapi_app
from app.services import auth_service


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture
def admin(db):
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"user": user, "token": token, "headers": {"Authorization": f"Bearer {token}"}}


@pytest.fixture
def apppilot_headers(db):
    role = db.query(models.Role).filter(models.Role.name == "apppilot").first()
    assert role is not None
    user = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    assert user is not None
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_seed_creates_apppilot_role_and_svc_user(db):
    auth_service.seed_roles_and_admin(db)

    role = db.query(models.Role).filter(models.Role.name == "apppilot").first()
    assert role is not None

    svc = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    assert svc is not None
    assert svc.role_id == role.id
    assert svc.is_active is True


def test_seed_idempotent_when_users_already_exist(db):
    # Session DB already has admin + svc-apppilot from init_db; re-seed must keep working.
    auth_service.seed_roles_and_admin(db)
    auth_service.seed_roles_and_admin(db)

    roles = {r.name for r in db.query(models.Role).all()}
    assert {"admin", "viewer", "apppilot"} <= roles
    assert db.query(models.User).filter(models.User.username == "svc-apppilot").count() == 1


def test_seed_repairs_inactive_svc_apppilot(db):
    svc = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    assert svc is not None
    svc.is_active = False
    viewer = db.query(models.Role).filter(models.Role.name == "viewer").first()
    svc.role_id = viewer.id
    db.commit()

    auth_service.seed_roles_and_admin(db)
    db.refresh(svc)

    apppilot = db.query(models.Role).filter(models.Role.name == "apppilot").first()
    assert svc.is_active is True
    assert svc.role_id == apppilot.id


def test_authz_apppilot_allowed_only_under_api_apppilot(client, apppilot_headers):
    # No router yet → 404 after authz passes (not 403).
    r = client.get("/api/apppilot/health", headers=apppilot_headers)
    assert r.status_code == 404

    r = client.post("/api/apppilot/anything", headers=apppilot_headers)
    assert r.status_code == 404

    r = client.get("/api/clusters", headers=apppilot_headers)
    assert r.status_code == 403

    r = client.get("/api/management/users", headers=apppilot_headers)
    assert r.status_code == 403


def test_authz_admin_still_full_access(client, admin):
    r = client.get("/api/management/users", headers=admin["headers"])
    assert r.status_code == 200


def test_create_service_token_allows_apppilot(client, admin, db):
    r = client.post(
        "/api/auth/tokens",
        headers=admin["headers"],
        json={"name": "apppilot-tok", "role": "apppilot"},
    )
    assert r.status_code == 200
    assert r.json()["role"] == "apppilot"
    assert r.json()["token"].startswith("wpat_")


def test_create_service_token_rejects_unknown_role(client, admin):
    r = client.post(
        "/api/auth/tokens",
        headers=admin["headers"],
        json={"name": "bad", "role": "superuser"},
    )
    assert r.status_code == 400
    assert "admin, viewer, apppilot" in r.json()["detail"]


def test_list_users_hides_svc_prefix(client, admin, db):
    r = client.get("/api/management/users", headers=admin["headers"])
    assert r.status_code == 200
    usernames = {u["username"] for u in r.json()}
    assert "svc-apppilot" not in usernames
    assert all(not name.startswith("svc-") for name in usernames)


def test_update_delete_svc_user_rejected(client, admin, db):
    svc = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    assert svc is not None

    r = client.put(
        f"/api/management/users/{svc.id}",
        headers=admin["headers"],
        json={"is_active": False},
    )
    assert r.status_code == 400
    assert "system service users" in r.json()["detail"]

    r = client.delete(f"/api/management/users/{svc.id}", headers=admin["headers"])
    assert r.status_code == 400
    assert "system service users" in r.json()["detail"]

    db.refresh(svc)
    assert svc.is_active is True
