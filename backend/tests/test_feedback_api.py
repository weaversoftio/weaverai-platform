"""POST /api/feedback (any signed-in user) and the admin list/status routes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import settings
from app.main import app as fastapi_app
from app.services import auth_service, feedback_service as svc

URL = "/api/feedback"


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


def _headers(db, *, role):
    r = db.query(models.Role).filter(models.Role.name == role).first()
    user = db.query(models.User).filter(models.User.role_id == r.id).first()
    if user is None:
        user = models.User(username=f"test-{role}", password_hash="x", role_id=r.id, is_active=True)
        db.add(user)
        db.commit()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}, user.username


@pytest.fixture
def admin(db):
    return _headers(db, role="admin")


@pytest.fixture
def viewer(db):
    return _headers(db, role="viewer")


def _body(**over):
    data = {"type": "idea", "message": "Add dark mode", "reply_email": "ada@example.com"}
    data.update(over)
    return data


@pytest.fixture
def mail(monkeypatch):
    box = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "feedback_notify_to", "team@example.com")
    monkeypatch.setattr(svc.mail_service, "send_message", lambda m: box.append(m))
    return box


def test_anonymous_gets_401(client):
    assert client.post(URL, json=_body()).status_code == 401


def test_admin_and_viewer_can_submit(client, db, admin, viewer, mail):
    for headers, username in (admin, viewer):
        r = client.post(URL, json=_body(), headers=headers)
        assert r.status_code == 201 and r.json() == {"status": "received"}
    rows = db.query(models.Feedback).order_by(models.Feedback.id).all()
    assert [x.username for x in rows] == [admin[1], viewer[1]]
    assert len(mail) == 2 and mail[0]["Reply-To"] == "ada@example.com"


def test_identity_comes_from_token_not_body(client, db, viewer, mail):
    r = client.post(URL, json=_body(username="root", role="admin"), headers=viewer[0])
    assert r.status_code == 422
    assert db.query(models.Feedback).count() == 0


def test_viewer_exception_is_exact_path(client, db, viewer, mail):
    headers = viewer[0]
    assert client.post(URL + "/", json=_body(), headers=headers).status_code == 403
    assert client.post(URL + "/1", json=_body(), headers=headers).status_code == 403
    assert client.post(URL + "?x=1", json=_body(), headers=headers).status_code == 201
    db.query(models.Feedback).delete()
    db.commit()
    assert client.patch(URL + "/1", json={"status": "closed"}, headers=headers).status_code == 403
    assert client.get(URL, headers=headers).status_code == 403
    assert client.post("/api/clusters", json={}, headers=headers).status_code == 403


def test_header_injection_is_rejected(client, db, admin, mail):
    r = client.post(URL, json=_body(reply_email="a@b.co\r\nBcc: x@y.z"), headers=admin[0])
    assert r.status_code == 422
    r = client.post(URL, json=_body(context={"page": "/a\r\nX: y"}), headers=admin[0])
    assert r.status_code == 422
    assert db.query(models.Feedback).count() == 0 and mail == []


def test_stored_even_without_smtp(client, db, admin, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    r = client.post(URL, json=_body(), headers=admin[0])
    assert r.status_code == 201
    assert db.query(models.Feedback).one().email_sent is False


def test_smtp_failure_still_201(client, db, admin, monkeypatch):
    def boom(_m):
        raise OSError("down")

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "feedback_notify_to", "team@example.com")
    monkeypatch.setattr(svc.mail_service, "send_message", boom)
    assert client.post(URL, json=_body(), headers=admin[0]).status_code == 201
    db.expire_all()
    assert db.query(models.Feedback).one().email_sent is False


def test_per_user_limit_gives_429(client, admin, mail):
    for _ in range(svc.PER_USER_LIMIT):
        assert client.post(URL, json=_body(), headers=admin[0]).status_code == 201
    assert client.post(URL, json=_body(), headers=admin[0]).status_code == 429


def test_admin_list_filter_and_status(client, db, admin, viewer, mail):
    client.post(URL, json=_body(message="first"), headers=viewer[0])
    client.post(URL, json=_body(message="second", type="bug"), headers=admin[0])
    items = client.get(URL, headers=admin[0]).json()["items"]
    assert [i["message"] for i in items] == ["second", "first"]
    fid = items[1]["id"]
    r = client.patch(f"{URL}/{fid}", json={"status": "replied"}, headers=admin[0])
    assert r.status_code == 200 and r.json()["status"] == "replied"
    only_new = client.get(URL, params={"status": "new"}, headers=admin[0]).json()["items"]
    assert [i["message"] for i in only_new] == ["second"]
    assert client.patch(f"{URL}/{fid}", json={"status": "bogus"}, headers=admin[0]).status_code == 422
    assert client.patch(f"{URL}/99999", json={"status": "closed"}, headers=admin[0]).status_code == 404
    assert client.get(URL, params={"limit": 0}, headers=admin[0]).status_code == 422
