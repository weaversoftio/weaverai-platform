"""SQLite-backed gallery import operations (Activity + Needs attention)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app import models

HISTORY_CAP = 50
LIVE_STATUSES = ("queued", "running")
FINISHED_STATUSES = ("completed", "failed", "cancelled")
CANCEL_BLOCKED_PHASES = ("finalizing",)


class OperationNotFound(Exception):
    pass


class OperationConflict(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def prune_history(db: Session) -> None:
    rows = (
        db.query(models.ModelImportOperation)
        .filter(models.ModelImportOperation.status.in_(FINISHED_STATUSES))
        .order_by(models.ModelImportOperation.finished_at.desc().nullslast())
        .all()
    )
    for stale in rows[HISTORY_CAP:]:
        db.delete(stale)


def create_operation(
    db: Session,
    *,
    target_node: str,
    gallery_model_name: str,
    filename: Optional[str] = None,
    size_bytes: Optional[int] = None,
    namespace: str = "inference",
    created_by: Optional[str] = None,
    phase: str = "uploading",
    status: str = "running",
    job_name: Optional[str] = None,
    bucket: Optional[str] = None,
    object_key: Optional[str] = None,
) -> models.ModelImportOperation:
    row = models.ModelImportOperation(
        job_name=job_name,
        namespace=namespace,
        target_node=target_node,
        gallery_model_name=gallery_model_name,
        filename=filename,
        size_bytes=size_bytes,
        bucket=bucket,
        object_key=object_key,
        phase=phase,
        status=status,
        started_at=_now(),
        created_by=created_by,
    )
    db.add(row)
    prune_history(db)
    db.commit()
    db.refresh(row)
    return row


def update_operation(
    db: Session,
    operation_id: int,
    *,
    phase: Optional[str] = None,
    status: Optional[str] = None,
    job_name: Optional[str] = None,
    error: Optional[str] = None,
    size_bytes: Optional[int] = None,
    progress_percent: Optional[int] = None,
    bucket: Optional[str] = None,
    object_key: Optional[str] = None,
) -> Optional[models.ModelImportOperation]:
    row = db.query(models.ModelImportOperation).filter_by(id=operation_id).first()
    if not row:
        return None
    if phase:
        row.phase = phase
    if status:
        row.status = status
    if job_name:
        row.job_name = job_name
    if error is not None:
        row.error = error
    if size_bytes is not None:
        row.size_bytes = size_bytes
    if progress_percent is not None:
        row.progress_percent = max(0, min(100, int(progress_percent)))
    if bucket is not None:
        row.bucket = bucket
    if object_key is not None:
        row.object_key = object_key
    db.commit()
    db.refresh(row)
    return row


def report_upload_progress(
    db: Session,
    operation_id: int,
    *,
    progress_percent: int,
) -> models.ModelImportOperation:
    """Update progress for a live uploading operation. Raises OperationNotFound
    / OperationConflict for invalid states."""
    row = get_operation(db, operation_id)
    if row.status not in LIVE_STATUSES:
        raise OperationConflict("Operation is not in progress")
    if row.phase != "uploading":
        return row
    updated = update_operation(db, operation_id, progress_percent=progress_percent)
    if not updated:
        raise OperationNotFound(f"Operation {operation_id} not found")
    return updated


def finalize_operation(
    db: Session,
    operation_id: int,
    *,
    status: str,
    error: Optional[str] = None,
    phase: Optional[str] = None,
) -> Optional[models.ModelImportOperation]:
    row = db.query(models.ModelImportOperation).filter_by(id=operation_id).first()
    if not row:
        return None
    row.status = status
    if phase:
        row.phase = phase
    if error is not None:
        row.error = error
    row.finished_at = _now()
    prune_history(db)
    db.commit()
    db.refresh(row)
    return row


def get_operation(db: Session, operation_id: int) -> models.ModelImportOperation:
    row = db.query(models.ModelImportOperation).filter_by(id=operation_id).first()
    if not row:
        raise OperationNotFound(f"operation {operation_id} not found")
    return row


def list_live(db: Session) -> List[models.ModelImportOperation]:
    """Running plus failed-undismissed, least-advanced first."""
    rows = (
        db.query(models.ModelImportOperation)
        .filter(models.ModelImportOperation.dismissed_at.is_(None))
        .filter(
            models.ModelImportOperation.status.in_(
                (*LIVE_STATUSES, "failed"),
            )
        )
        .all()
    )
    phase_rank = {
        "queued": 0,
        "uploading": 1,
        "extracting": 2,
        "verifying": 3,
        "finalizing": 4,
    }
    rows.sort(
        key=lambda r: (
            0 if r.status == "failed" else 1,
            phase_rank.get(r.phase, 9),
            r.started_at or _now(),
        )
    )
    return rows


def list_history(db: Session) -> List[models.ModelImportOperation]:
    return (
        db.query(models.ModelImportOperation)
        .filter(models.ModelImportOperation.status.in_(FINISHED_STATUSES))
        .order_by(models.ModelImportOperation.finished_at.desc().nullslast())
        .limit(HISTORY_CAP)
        .all()
    )


def cancel_operation(
    db: Session,
    operation_id: int,
    *,
    cluster_api_url: str,
    cluster_token: str,
) -> models.ModelImportOperation:
    from app.services.model_upload_service import stop_import_job

    row = get_operation(db, operation_id)
    if row.status not in LIVE_STATUSES:
        raise OperationConflict("Only a queued or running import can be cancelled")
    if row.phase in CANCEL_BLOCKED_PHASES:
        raise OperationConflict("Cannot cancel once the import is finalizing")
    if row.job_name:
        stop_import_job(row.job_name, row.namespace, cluster_api_url, cluster_token)
    return finalize_operation(db, operation_id, status="cancelled") or row


def dismiss_operation(db: Session, operation_id: int) -> models.ModelImportOperation:
    row = get_operation(db, operation_id)
    if row.status not in FINISHED_STATUSES:
        raise OperationConflict("Only a finished import can be dismissed")
    row.dismissed_at = _now()
    if not row.finished_at:
        row.finished_at = row.dismissed_at
    db.commit()
    db.refresh(row)
    return row


def retry_operation(db: Session, operation_id: int) -> Tuple[models.ModelImportOperation, str, str]:
    row = get_operation(db, operation_id)
    if row.status != "failed":
        raise OperationConflict("Only a failed import can be retried")
    row.dismissed_at = _now()
    if not row.finished_at:
        row.finished_at = row.dismissed_at
    db.commit()
    db.refresh(row)
    return row, row.target_node, row.gallery_model_name


def clear_history(db: Session) -> int:
    # Keep live rows and undismissed failures; clear completed/cancelled
    # plus dismissed failures.
    rows = (
        db.query(models.ModelImportOperation)
        .filter(models.ModelImportOperation.status.in_(FINISHED_STATUSES))
        .filter(
            (models.ModelImportOperation.status != "failed")
            | (models.ModelImportOperation.dismissed_at.isnot(None))
        )
        .all()
    )
    count = len(rows)
    for row in rows:
        db.delete(row)
    db.commit()
    return count
