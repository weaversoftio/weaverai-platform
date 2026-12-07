"""In-app feedback: any signed-in user submits; admins list and set a status.

``POST /api/feedback`` is the one write a viewer may call (exact-path exception in
``main.authz_middleware``). Identity comes from the token, never from the body.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.services import auth_service, feedback_service as svc, mail_service

router = APIRouter(tags=["feedback"])


def _require_admin(request: Request) -> None:
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


@router.post("/api/feedback", response_model=schemas.FeedbackAccepted, status_code=201)
def submit_feedback(
    payload: schemas.FeedbackCreate,
    request: Request,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
):
    username = auth_service.get_actor_label(request) or "unknown"
    role = getattr(request.state, "role", None) or "unknown"
    if svc.over_limit(db, username):
        raise HTTPException(status_code=429, detail="Too much feedback sent recently. Please try again later.")
    row = svc.store(db, payload, username, role)
    background.add_task(svc.send_notification, row.id)
    return schemas.FeedbackAccepted()


@router.get("/api/feedback", response_model=schemas.FeedbackListResponse)
def list_feedback(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    status_filter: Optional[str] = Query(None, alias="status", pattern="^(new|replied|closed)$"),
    db: Session = Depends(get_db),
):
    _require_admin(request)
    query = db.query(models.Feedback)
    if status_filter:
        query = query.filter(models.Feedback.status == status_filter)
    rows = query.order_by(models.Feedback.created_at.desc(), models.Feedback.id.desc()).limit(limit).all()
    return schemas.FeedbackListResponse(items=[svc.to_item(r) for r in rows])


@router.patch("/api/feedback/{feedback_id}", response_model=schemas.FeedbackAdminItem)
def update_feedback_status(
    feedback_id: int,
    payload: schemas.FeedbackStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_admin(request)
    row = db.get(models.Feedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Feedback not found")
    row.status = payload.status
    db.commit()
    db.refresh(row)
    return svc.to_item(row)


def _recipients_response(db: Session) -> schemas.FeedbackRecipientsResponse:
    return schemas.FeedbackRecipientsResponse(
        recipients=svc.recipients(db),
        source=svc.recipients_source(db),
        smtp_configured=mail_service.smtp_configured(),
    )


@router.get("/api/feedback/settings", response_model=schemas.FeedbackRecipientsResponse)
def get_feedback_settings(request: Request, db: Session = Depends(get_db)):
    """Admin-only: who receives feedback notification mail."""
    _require_admin(request)
    return _recipients_response(db)


@router.put("/api/feedback/settings", response_model=schemas.FeedbackRecipientsResponse)
def update_feedback_settings(
    payload: schemas.FeedbackRecipientsUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_admin(request)
    svc.save_recipients(db, payload.recipients)
    return _recipients_response(db)
