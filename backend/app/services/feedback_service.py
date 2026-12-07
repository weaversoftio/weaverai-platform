"""In-app feedback: rate limits, storage and notification mail."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import settings
from app.database import SessionLocal
from app.services import mail_service, platform_settings_service

logger = logging.getLogger(__name__)

PER_USER_LIMIT = 5
OVERALL_LIMIT = 100
WINDOW = timedelta(hours=1)


def parse_recipients(raw: Optional[str]) -> List[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def saved_recipients(db: Session) -> List[str]:
    row = platform_settings_service.get_or_create_settings(db)
    return parse_recipients(row.feedback_notify_to)


def recipients(db: Optional[Session] = None) -> List[str]:
    """Admin-saved recipients win; otherwise the ``FEEDBACK_NOTIFY_TO`` env setting."""
    if db is not None:
        saved = saved_recipients(db)
        if saved:
            return saved
    return parse_recipients(settings.feedback_notify_to)


def recipients_source(db: Session) -> str:
    if saved_recipients(db):
        return "database"
    return "environment" if parse_recipients(settings.feedback_notify_to) else "none"


def save_recipients(db: Session, values: List[str]) -> None:
    row = platform_settings_service.get_or_create_settings(db)
    row.feedback_notify_to = ", ".join(values) or None
    db.commit()


def over_limit(db: Session, username: str, now: Optional[datetime] = None) -> bool:
    since = (now or datetime.utcnow()) - WINDOW
    recent = db.query(func.count(models.Feedback.id)).filter(models.Feedback.created_at >= since)
    if (recent.scalar() or 0) >= OVERALL_LIMIT:
        return True
    return (recent.filter(models.Feedback.username == username).scalar() or 0) >= PER_USER_LIMIT


def store(db: Session, payload: schemas.FeedbackCreate, username: str, role: str) -> models.Feedback:
    context = payload.context.model_dump() if payload.context else None
    row = models.Feedback(
        type=payload.type,
        message=payload.message,
        username=username,
        role=role,
        reply_email=payload.reply_email,
        context=json.dumps(context) if context else None,
        status="new",
        email_sent=False,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def to_item(row: models.Feedback) -> schemas.FeedbackAdminItem:
    return schemas.FeedbackAdminItem(
        id=row.id,
        type=row.type,
        message=row.message,
        username=row.username,
        role=row.role,
        reply_email=row.reply_email,
        context=json.loads(row.context) if row.context else None,
        status=row.status,
        email_sent=row.email_sent,
        created_at=row.created_at,
    )


def build_email(row: models.Feedback, to: List[str]) -> EmailMessage:
    context = json.loads(row.context) if row.context else {}
    message = EmailMessage()
    message["Subject"] = f"WeaverAI Platform feedback ({row.type})"
    message["From"] = mail_service.smtp_from_address()
    message["To"] = ", ".join(to)
    message["Reply-To"] = row.reply_email
    message.set_content(
        "New feedback from the platform\n\n"
        f"Type: {row.type}\n"
        f"User: {row.username} ({row.role})\n"
        f"Reply to: {row.reply_email} (entered by the user, not verified)\n"
        f"Page: {context.get('page') or '-'}\n"
        f"Version: {context.get('version') or '-'}\n"
        f"Browser: {context.get('browser') or '-'}\n"
        f"Received: {row.created_at:%Y-%m-%d %H:%M} UTC\n\n"
        f"Message:\n{row.message}\n"
    )
    return message


def send_notification(row_id: int) -> None:
    """Email a stored feedback row. Runs as a background task: never raises."""
    db = SessionLocal()
    try:
        to = recipients(db)
        if not to or not mail_service.smtp_configured():
            return
        row = db.get(models.Feedback, row_id)
        if row is None:
            return
        mail_service.send_message(build_email(row, to))
        row.email_sent = True
        db.commit()
    except Exception:
        logger.warning("Failed to send feedback mail (feedback %s)", row_id, exc_info=True)
        db.rollback()
    finally:
        db.close()
