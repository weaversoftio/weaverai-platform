from email.message import EmailMessage

import pytest

from app.config import settings
from app.services import mail_service


class _FakeSMTP:
    calls: list = []

    def __init__(self, host, port, timeout=None):
        _FakeSMTP.calls.append(("init", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        _FakeSMTP.calls.append(("starttls",))

    def login(self, user, password):
        _FakeSMTP.calls.append(("login", user, password))

    def send_message(self, message):
        _FakeSMTP.calls.append(("send", message["Subject"]))


@pytest.fixture(autouse=True)
def _fake_smtp(monkeypatch):
    _FakeSMTP.calls = []
    monkeypatch.setattr(mail_service.smtplib, "SMTP", _FakeSMTP)


def test_smtp_configured_follows_host(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    assert mail_service.smtp_configured() is False
    monkeypatch.setattr(settings, "smtp_host", " smtp.test ")
    assert mail_service.smtp_configured() is True


def test_from_address_fallbacks(monkeypatch):
    monkeypatch.setattr(settings, "smtp_from", "")
    monkeypatch.setattr(settings, "smtp_user", "")
    assert mail_service.smtp_from_address() == "weaverai@localhost"
    monkeypatch.setattr(settings, "smtp_user", "mailer@example.com")
    assert mail_service.smtp_from_address() == "mailer@example.com"
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    assert mail_service.smtp_from_address() == "noreply@example.com"


def test_send_message_uses_starttls_login_and_send(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_port", 587)
    monkeypatch.setattr(settings, "smtp_user", "u")
    monkeypatch.setattr(settings, "smtp_password", "p")
    monkeypatch.setattr(settings, "smtp_starttls", True)
    msg = EmailMessage()
    msg["Subject"] = "hello"
    msg.set_content("x")
    mail_service.send_message(msg)
    assert _FakeSMTP.calls == [("init", "smtp.test", 587), ("starttls",), ("login", "u", "p"), ("send", "hello")]


def test_send_message_skips_starttls_and_login_when_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_user", "")
    monkeypatch.setattr(settings, "smtp_starttls", False)
    msg = EmailMessage()
    msg["Subject"] = "hi"
    msg.set_content("x")
    mail_service.send_message(msg)
    assert [c[0] for c in _FakeSMTP.calls] == ["init", "send"]
