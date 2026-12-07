"""POST /api/auth/password-login: Keycloak ROPC sign-in and rate limit.

The Keycloak token endpoint is faked in-process with respx.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import models
from app.config import settings
from app.main import app as fastapi_app
from app.services import auth_service, password_login_service

ISSUER = "http://kc.test/realms/weaverai"
URL = "/api/auth/password-login"
PW = "Some-Pass-123!"


class FakeKeycloak:
    """Password grant only, with Keycloak's direct-grant error ordering."""

    def __init__(self) -> None:
        self.users: Dict[str, Dict[str, Any]] = {}
        self.passwords: Dict[str, str] = {}
        self.client_roles: Dict[str, List[str]] = {}
        self.default_roles = ["viewer"]
        self.ropc_calls = 0
        self.down = False

    def add_user(self, email: str, password: Optional[str] = PW, *, required_actions=None) -> str:
        uid = str(uuid.uuid4())
        self.users[uid] = {
            "id": uid,
            "username": email,
            "email": email,
            "enabled": True,
            "requiredActions": list(required_actions or []),
        }
        if password is not None:
            self.passwords[uid] = password
        return uid

    def _find(self, login: str) -> Optional[str]:
        login = login.lower()
        for uid, u in self.users.items():
            if str(u.get("username", "")).lower() == login or str(u.get("email", "")).lower() == login:
                return uid
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down", request=request)
        assert request.url.path == "/realms/weaverai/protocol/openid-connect/token"
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert form.get("grant_type") == "password"
        assert form["client_id"] == auth_service.KEYCLOAK_CLIENT_ID
        self.ropc_calls += 1
        bad = httpx.Response(401, json={"error": "invalid_grant", "error_description": "Invalid user credentials"})
        uid = self._find(form.get("username", ""))
        if uid is None:
            return bad
        if not self.users[uid].get("enabled", True):
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Account disabled"})
        if self.passwords.get(uid) != form.get("password"):
            return bad
        if self.users[uid].get("requiredActions"):
            return httpx.Response(
                400, json={"error": "invalid_grant", "error_description": "Account is not fully set up"}
            )
        return httpx.Response(200, json={"access_token": f"tok-{uid}", "refresh_token": "r", "expires_in": 300})

    def claims_for(self, token: str) -> Dict[str, Any]:
        uid = token.removeprefix("tok-")
        u = self.users[uid]
        return {
            "sub": uid,
            "preferred_username": u["username"],
            "email": u.get("email"),
            "email_verified": True,
            "azp": auth_service.KEYCLOAK_CLIENT_ID,
            "resource_access": {
                auth_service.KEYCLOAK_CLIENT_ID: {"roles": self.client_roles.get(uid, self.default_roles)}
            },
        }


@pytest.fixture
def kc(monkeypatch):
    monkeypatch.setattr(settings, "keycloak_internal_issuer_url", ISSUER)
    monkeypatch.setattr(settings, "keycloak_issuer_url", ISSUER)
    monkeypatch.setattr(settings, "keycloak_password_login_enabled", True)
    monkeypatch.setattr(auth_service, "KEYCLOAK_INTERNAL_ISSUER_URL", ISSUER)
    monkeypatch.setattr(auth_service, "keycloak_enabled", lambda: True)
    password_login_service.rate_limiter.reset()
    fake = FakeKeycloak()
    monkeypatch.setattr(auth_service, "validate_keycloak_token", fake.claims_for)
    with respx.mock(assert_all_called=False) as router:
        router.route(host="kc.test").mock(side_effect=fake.handler)
        yield fake
    password_login_service.rate_limiter.reset()


@pytest.fixture
def client(monkeypatch):
    from app.database import get_db

    monkeypatch.delenv("WEAVERAI_DISABLE_AUTHZ", raising=False)
    # conftest's `client` fixture can leave a stale get_db override behind.
    monkeypatch.delitem(fastapi_app.dependency_overrides, get_db, raising=False)
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def _cleanup_sessions(db):
    yield
    db.query(models.Session).delete()
    db.commit()


# --- config / flag -------------------------------------------------------------


def test_auth_config_reports_password_login(client, kc, monkeypatch):
    assert client.get("/api/auth/config").json()["password_login_enabled"] is True
    monkeypatch.setattr(settings, "keycloak_password_login_enabled", False)
    assert client.get("/api/auth/config").json()["password_login_enabled"] is False


def test_auth_config_false_without_keycloak(client, monkeypatch):
    monkeypatch.setattr(settings, "keycloak_password_login_enabled", True)
    assert not auth_service.keycloak_enabled()
    assert client.get("/api/auth/config").json()["password_login_enabled"] is False


def test_flag_off_404(client, kc, monkeypatch):
    monkeypatch.setattr(settings, "keycloak_password_login_enabled", False)
    kc.add_user("alice@example.com")
    r = client.post(URL, json={"username": "alice@example.com", "password": PW})
    assert r.status_code == 404
    assert kc.ropc_calls == 0


# --- sign-in -------------------------------------------------------------------


def test_success_sets_session_cookie_and_role(client, kc, db):
    uid = kc.add_user("alice@example.com")
    r = client.post(URL, json={"username": "ALICE@example.com ", "password": PW})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "role": "viewer", "username": "alice@example.com"}
    assert "waip_session" in r.cookies
    assert "httponly" in r.headers["set-cookie"].lower()
    row = db.query(models.Session).filter(models.Session.user_sub == uid).one()
    assert row.role == "viewer" and row.email_verified is True
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["role"] == "viewer"


def test_success_admin_role(client, kc):
    uid = kc.add_user("bob@example.com")
    kc.client_roles[uid] = ["admin", "viewer"]
    r = client.post(URL, json={"username": "bob@example.com", "password": PW})
    assert r.status_code == 200
    assert r.json()["role"] == "admin"


def test_wrong_password_and_unknown_user_same_401(client, kc):
    kc.add_user("alice@example.com")
    for body in (
        {"username": "alice@example.com", "password": "nope"},
        {"username": "ghost@example.com", "password": "nope"},
    ):
        r = client.post(URL, json=body)
        assert r.status_code == 401
        assert r.json() == {"detail": "Invalid email or password"}
        assert "waip_session" not in r.cookies


def test_user_without_password_is_401(client, kc):
    kc.add_user("sso-only@example.com", password=None)
    r = client.post(URL, json={"username": "sso-only@example.com", "password": "whatever1"})
    assert r.status_code == 401


def test_disabled_account_403(client, kc):
    uid = kc.add_user("alice@example.com")
    kc.users[uid]["enabled"] = False
    r = client.post(URL, json={"username": "alice@example.com", "password": PW})
    assert r.status_code == 403
    assert r.json()["detail"] == "This account is disabled"


def test_keycloak_unreachable_503(client, kc):
    kc.add_user("alice@example.com")
    kc.down = True
    r = client.post(URL, json={"username": "alice@example.com", "password": PW})
    assert r.status_code == 503


def test_no_role_is_403(client, kc):
    uid = kc.add_user("alice@example.com")
    kc.client_roles[uid] = []
    r = client.post(URL, json={"username": "alice@example.com", "password": PW})
    assert r.status_code == 403
    assert "waip_session" not in r.cookies


def test_pending_required_action_finishes_via_sso(client, kc):
    kc.add_user("alice@example.com", required_actions=["UPDATE_PASSWORD"])
    r = client.post(URL, json={"username": "alice@example.com", "password": PW})
    assert r.status_code == 403
    assert r.json()["detail"] == "Please sign in with SSO to finish setting up your account"
    assert "waip_session" not in r.cookies


# --- abuse -----------------------------------------------------------------------


def test_rate_limit_per_username_and_ip(client, kc):
    kc.add_user("alice@example.com")
    for _ in range(password_login_service.RATE_LIMIT_ATTEMPTS):
        assert client.post(URL, json={"username": "alice@example.com", "password": "bad"}).status_code == 401
    r = client.post(URL, json={"username": "ALICE@example.com", "password": PW})
    assert r.status_code == 429
    calls = kc.ropc_calls
    # Different username from the same IP is a separate bucket.
    assert client.post(URL, json={"username": "other@example.com", "password": "bad"}).status_code == 401
    assert kc.ropc_calls == calls + 1
