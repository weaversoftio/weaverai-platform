"""Outbound mail helpers shared by serving alerts and feedback notifications."""
from __future__ import annotations

import smtplib
from email.message import EmailMessage

from app.config import settings


def smtp_configured() -> bool:
    return bool((settings.smtp_host or "").strip())


def smtp_from_address() -> str:
    return (
        (settings.smtp_from or "").strip()
        or (settings.smtp_user or "").strip()
        or "weaverai@localhost"
    )


def send_message(message: EmailMessage) -> None:
    """Send via the configured SMTP server. Raises on failure; callers decide how to handle it."""
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as client:
        if settings.smtp_starttls:
            client.starttls()
        if (settings.smtp_user or "").strip():
            client.login(settings.smtp_user, settings.smtp_password)
        client.send_message(message)
