"""Feedback service: limits, storage, notification mail."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from app import models, schemas
from app.config import settings
from app.services import feedback_service as svc


def _payload(**over):
    data = {"type": "bug", "message": "It broke", "reply_email": "ada@example.com"}
    data.update(over)
    return schemas.FeedbackCreate(**data)


def test_store_writes_row_with_identity_and_context(db):
    row = svc.store(
        db,
        _payload(context={"page": "/v2/apps", "version": "1.2.3", "browser": "Firefox"}),
        "alice",
        "admin",
    )
    assert row.id and row.status == "new" and row.email_sent is False
    assert (row.username, row.role, row.type) == ("alice", "admin", "bug")
    assert svc.to_item(row).context == {"page": "/v2/apps", "version": "1.2.3", "browser": "Firefox"}


def test_store_without_context(db):
    row = svc.store(db, _payload(), "alice", "viewer")
    assert row.context is None and svc.to_item(row).context is None


def test_per_user_and_overall_limits(db):
    for _ in range(svc.PER_USER_LIMIT):
        svc.store(db, _payload(), "alice", "admin")
    assert svc.over_limit(db, "alice") is True
    assert svc.over_limit(db, "someone-else") is False
    # old rows fall out of the window
    later = datetime.utcnow() + svc.WINDOW + timedelta(minutes=1)
    assert svc.over_limit(db, "alice", now=later) is False


def test_overall_limit(db, monkeypatch):
    monkeypatch.setattr(svc, "OVERALL_LIMIT", 3)
    for i in range(3):
        svc.store(db, _payload(), f"user{i}", "viewer")
    assert svc.over_limit(db, "fresh") is True


def test_build_email_subject_and_reply_to(db):
    row = svc.store(db, _payload(type="idea", message="Add dark mode"), "alice", "admin")
    msg = svc.build_email(row, ["team@example.com"])
    assert msg["Subject"] == "WeaverAI Platform feedback (idea)"
    assert msg["Reply-To"] == "ada@example.com"
    assert msg["To"] == "team@example.com"
    assert "Add dark mode" in msg.get_content()


@pytest.mark.parametrize(
    "over",
    [
        {"type": "other"},
        {"message": "   "},
        {"message": "x" * 2001},
        {"reply_email": "not-an-email"},
        {"reply_email": "a@b.co\r\nBcc: x@y.z"},
        {"context": {"page": "/a\nb"}},
        {"context": {"browser": "x" * 201}},
        {"username": "root"},
    ],
)
def test_payload_validation(over):
    with pytest.raises(ValidationError):
        _payload(**over)


def test_payload_accepts_2000_chars_and_multiline():
    assert _payload(message="a\nb" + "x" * 1997).message.startswith("a\nb")


def test_send_notification_marks_sent(db, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "feedback_notify_to", "team@example.com")
    monkeypatch.setattr(svc.mail_service, "send_message", lambda m: sent.append(m))
    row = svc.store(db, _payload(), "alice", "admin")
    svc.send_notification(row.id)
    assert len(sent) == 1
    db.expire_all()
    assert db.get(models.Feedback, row.id).email_sent is True


def test_send_notification_skipped_without_smtp(db, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "feedback_notify_to", "team@example.com")
    row = svc.store(db, _payload(), "alice", "admin")
    svc.send_notification(row.id)
    db.expire_all()
    assert db.get(models.Feedback, row.id).email_sent is False


def test_send_notification_failure_is_swallowed(db, monkeypatch):
    def boom(_m):
        raise OSError("smtp down")

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "feedback_notify_to", "team@example.com")
    monkeypatch.setattr(svc.mail_service, "send_message", boom)
    row = svc.store(db, _payload(), "alice", "admin")
    svc.send_notification(row.id)  # must not raise
    db.expire_all()
    assert db.get(models.Feedback, row.id).email_sent is False
