import datetime as dt

import httpx
import pytest

from app import models
from app.services import auth_service

URL = "http://keycloak.test/realms/weaverai/protocol/openid-connect/token"


def _make_session(db, sid="sess-1"):
    now = dt.datetime.now(dt.timezone.utc)
    s = models.Session(
        id=sid,
        user_sub="u1",
        username="u1",
        role="admin",
        access_token="old-access",
        refresh_token="old-refresh",
        access_token_expires_at=now - dt.timedelta(minutes=5),
        expires_at=now + dt.timedelta(hours=8),
    )
    db.add(s)
    db.commit()
    return s


def _http_error(status, body):
    req = httpx.Request("POST", URL)
    return httpx.HTTPStatusError("err", request=req, response=httpx.Response(status, json=body, request=req))


@pytest.fixture(autouse=True)
def _reset_state(db):
    auth_service._refresh_backoff_until.clear()
    yield
    auth_service._refresh_backoff_until.clear()
    db.rollback()
    db.query(models.Session).filter(models.Session.id == "sess-1").delete()
    db.commit()


def test_invalid_grant_drops_session(db, monkeypatch):
    s = _make_session(db)

    def dead(_rt):
        raise _http_error(400, {"error": "invalid_grant", "error_description": "Token is not active"})

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", dead)

    assert auth_service.refresh_session_if_needed(db, s) is False
    assert auth_service.get_session(db, "sess-1") is None


def test_other_400_keeps_session_and_backs_off(db, monkeypatch):
    s = _make_session(db)
    calls = []

    def bad(_rt):
        calls.append(1)
        raise _http_error(400, {"error": "unauthorized_client"})

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", bad)

    assert auth_service.refresh_session_if_needed(db, s) is True
    assert auth_service.refresh_session_if_needed(db, s) is True
    assert len(calls) == 1  # second call is inside the backoff window
    assert auth_service.get_session(db, "sess-1") is not None


def test_transient_error_keeps_session_and_backs_off(db, monkeypatch):
    s = _make_session(db)
    calls = []

    def down(_rt):
        calls.append(1)
        raise httpx.ConnectError("keycloak down")

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", down)

    assert auth_service.refresh_session_if_needed(db, s) is True
    assert auth_service.refresh_session_if_needed(db, s) is True
    assert len(calls) == 1


def test_successful_refresh_updates_tokens(db, monkeypatch):
    s = _make_session(db)
    monkeypatch.setattr(
        auth_service,
        "refresh_keycloak_token",
        lambda _rt: {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 300},
    )

    assert auth_service.refresh_session_if_needed(db, s) is True
    db.expire_all()
    got = auth_service.get_session(db, "sess-1")
    assert got.access_token == "new-access"
    assert got.refresh_token == "new-refresh"


def test_concurrent_refresh_already_done_is_not_dropped(db, monkeypatch):
    """A parallel request already rotated the token: our stale copy must not drop the session."""
    s = _make_session(db)

    def rotated_elsewhere(_rt):
        # Simulate the other request committing fresh tokens before ours is rejected.
        other = db.query(models.Session).filter(models.Session.id == "sess-1").one()
        other.refresh_token = "rotated-refresh"
        other.access_token_expires_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)
        db.commit()
        raise _http_error(400, {"error": "invalid_grant", "error_description": "Token is not active"})

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", rotated_elsewhere)

    assert auth_service.refresh_session_if_needed(db, s) is True
    assert auth_service.get_session(db, "sess-1") is not None


def test_issuer_mismatch_does_not_drop_session(db, monkeypatch):
    """A config-type invalid_grant must not log users out: it would hit every session."""
    s = _make_session(db)

    def mismatch(_rt):
        raise _http_error(
            400,
            {
                "error": "invalid_grant",
                "error_description": "Invalid token issuer. Expected 'http://keycloak.platform.svc.cluster.local/realms/weaverai'",
            },
        )

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", mismatch)

    assert auth_service.refresh_session_if_needed(db, s) is True
    assert auth_service.get_session(db, "sess-1") is not None


@pytest.mark.parametrize("reason", ["Session not active", "Stale token", "Token is not active"])
def test_end_of_session_reasons_drop_session(db, monkeypatch, reason):
    s = _make_session(db)

    def dead(_rt):
        raise _http_error(400, {"error": "invalid_grant", "error_description": reason})

    monkeypatch.setattr(auth_service, "refresh_keycloak_token", dead)

    assert auth_service.refresh_session_if_needed(db, s) is False


def _capture_post(monkeypatch):
    seen = {}

    def fake_post(url, data=None, headers=None, **kw):
        seen["url"], seen["headers"] = url, headers or {}
        req = httpx.Request("POST", url)
        return httpx.Response(200, json={"access_token": "a"}, request=req)

    monkeypatch.setattr(auth_service.httpx, "post", fake_post)
    return seen


def test_refresh_sends_public_host_so_keycloak_issues_the_public_issuer(monkeypatch):
    monkeypatch.setattr(auth_service, "KEYCLOAK_ISSUER_URL", "https://auth.example.com/realms/weaverai")
    monkeypatch.setattr(
        auth_service, "KEYCLOAK_INTERNAL_ISSUER_URL", "http://keycloak.platform.svc.cluster.local/realms/weaverai"
    )
    seen = _capture_post(monkeypatch)

    auth_service.refresh_keycloak_token("rt")

    assert seen["url"].startswith("http://keycloak.platform.svc.cluster.local/")
    assert seen["headers"]["X-Forwarded-Host"] == "auth.example.com"
    assert seen["headers"]["X-Forwarded-Proto"] == "https"


def test_refresh_sends_no_forwarding_headers_when_issuer_is_not_split(monkeypatch):
    url = "https://auth.example.com/realms/weaverai"
    monkeypatch.setattr(auth_service, "KEYCLOAK_ISSUER_URL", url)
    monkeypatch.setattr(auth_service, "KEYCLOAK_INTERNAL_ISSUER_URL", url)
    seen = _capture_post(monkeypatch)

    auth_service.refresh_keycloak_token("rt")

    assert "X-Forwarded-Host" not in seen["headers"]
