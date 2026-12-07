"""Viewers can resolve an app UI's URL; authz rejections still carry CORS headers."""
import pytest
from fastapi.testclient import TestClient

from app import models
from app.main import app as fastapi_app
from app.main import _viewer_request_allowed
from app.services import auth_service

ORIGIN = "https://demo.platform.example"


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture
def viewer_headers(db):
    role = db.query(models.Role).filter(models.Role.name == "viewer").first()
    user = db.query(models.User).filter(models.User.username == "ui-viewer").first()
    if user is None:
        user = models.User(
            username="ui-viewer",
            password_hash=auth_service.hash_password("x-unused-password-1"),
            role_id=role.id,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    "path",
    [
        "/api/components/open-webui/ensure-httproute",
        "/api/common-bs/components/keycloak/ensure-httproute",
        "/api/gateway/components/litellm/ensure-httproute",
        "/api/databases/postgres-main/ensure-httproute",
    ],
)
def test_viewer_may_post_ensure_httproute(path):
    assert _viewer_request_allowed("POST", path) is True


@pytest.mark.parametrize(
    "path",
    [
        "/api/components/open-webui/install",
        "/api/components/open-webui/ensure-httproute/extra",
        "/api/components/../management/ensure-httproute",
        "/api/management/x/ensure-httproute",
        "/api/components//ensure-httproute",
    ],
)
def test_viewer_other_posts_still_denied(path):
    assert _viewer_request_allowed("POST", path) is False


def test_viewer_ensure_httproute_passes_authz(viewer_headers):
    # Only authz is under test: whatever the route itself returns (404 for an
    # unknown component, or 500 if another test left a stale get_db override),
    # it must not be the middleware's 401/403.
    client = TestClient(fastapi_app, raise_server_exceptions=False)
    r = client.post(
        "/api/components/definitely-not-installed/ensure-httproute",
        headers=viewer_headers,
    )
    assert r.status_code not in (401, 403), r.text


def test_viewer_denied_write_is_403_with_cors_headers(client, viewer_headers):
    r = client.post(
        "/api/components/open-webui/install",
        headers={**viewer_headers, "Origin": ORIGIN},
    )
    assert r.status_code == 403
    assert r.headers.get("access-control-allow-origin") in (ORIGIN, "*")


def test_unauthenticated_401_has_cors_headers(client):
    r = client.get("/api/components/with-ui", headers={"Origin": ORIGIN})
    assert r.status_code == 401
    assert r.headers.get("access-control-allow-origin") in (ORIGIN, "*")
