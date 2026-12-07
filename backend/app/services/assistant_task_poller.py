"""Poller for standing background tasks (`models.AssistantTask`).

There's no in-process queue/pub-sub anywhere in this backend (see
`assistant_service.py`'s module docstring), and the production deployment
runs multiple uvicorn workers -- so "claim a due task" has to be a plain SQL
guarded UPDATE that works without `RETURNING` (the default `DATABASE_URL` is
SQLite; see `backend/deploy/values.yaml`), not an in-memory lock.

Each poll tick: sweep expired `claim_status='running'` leases back to idle,
then cheaply select candidate due task ids, then attempt a guarded claim
UPDATE per candidate and hand every won claim to a dedicated
`ThreadPoolExecutor` (mirrors `backup_service.py`'s module-level executor
idiom) so one slow multi-round-trip turn never blocks the loop from claiming
the next due task. `next_run_at` is always computed from the run's *start*
(`claimed_at`), not its completion, so cadence doesn't drift with variable
run duration.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import update

from app import models
from app.config import settings
from app.database import SessionLocal
from app.services import assistant_service, registry_credentials_service

logger = logging.getLogger(__name__)

# Stable per-process identifier for the `claimed_by` column -- purely
# diagnostic (there's no cross-worker registry that reads it back), but
# useful for telling which worker last touched a stuck row.
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="assistant-task")

_started = False
_start_lock = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _reclaim_expired_leases(db) -> None:
    """Reset any claim whose lease has expired (a worker likely died mid-run)
    back to idle so another worker can pick the task back up. No rowcount
    check needed: multiple workers racing to reset the same stuck row to idle
    is harmless -- the loser's UPDATE just matches zero rows.
    """
    cutoff = _utcnow() - timedelta(seconds=settings.assistant_task_lease_seconds)
    db.execute(
        update(models.AssistantTask)
        .where(models.AssistantTask.claim_status == "running", models.AssistantTask.claimed_at < cutoff)
        .values(claim_status="idle")
        # Plain SQL UPDATE, no ORM-side WHERE re-evaluation against
        # already-loaded objects in this Session's identity map -- needed
        # both because we don't hold/need those objects here and because
        # SQLite round-trips DateTime(timezone=True) columns as naive
        # datetimes, which the default "evaluate" sync strategy cannot
        # compare against the timezone-aware `cutoff` above.
        .execution_options(synchronize_session=False)
    )
    db.commit()


def claim_task(db, task_id: int) -> bool:
    """Attempt to atomically claim one due, enabled, idle task.

    Guarded UPDATE (idle -> running) re-checked at write time, not just at
    the earlier candidate-select read -- `rowcount == 1` is the only signal
    that matters: it means *this* call's WHERE clause matched and won, which
    is exactly what makes two workers racing the same due row safe without
    `RETURNING` (SQLite serializes writers itself; the same guarded-UPDATE
    shape holds under Postgres row-level locking too, if this ever migrates).
    """
    now = _utcnow()
    result = db.execute(
        update(models.AssistantTask)
        .where(
            models.AssistantTask.id == task_id,
            models.AssistantTask.enabled.is_(True),
            models.AssistantTask.claim_status == "idle",
            models.AssistantTask.next_run_at <= now,
        )
        .values(claim_status="running", claimed_by=WORKER_ID, claimed_at=now)
        .execution_options(synchronize_session=False)  # see _reclaim_expired_leases' comment above
    )
    db.commit()
    return result.rowcount == 1


def _reschedule_and_release(db, task: models.AssistantTask, *, status: str, error: Optional[str] = None) -> None:
    """Common tail for every `_fire_task` outcome (succeeded/failed/skipped):
    bump run_count, stamp last_run_at/status/error, compute the next
    next_run_at from this run's *start* (claimed_at), and release the claim.
    """
    run_start = task.claimed_at or _utcnow()
    task.last_run_at = _utcnow()
    task.last_run_status = status
    task.last_error = error
    task.run_count = (task.run_count or 0) + 1
    task.next_run_at = run_start + timedelta(seconds=task.interval_seconds)
    task.claim_status = "idle"
    task.claimed_by = None
    db.commit()


def _fire_task(task_id: int) -> None:
    """Runs on the executor thread: own `SessionLocal()` + `asyncio.run`,
    mirroring `app/api/assistant.py::_run_turn_background` (a request-scoped
    session isn't thread/loop-safe to reuse from a background thread).
    Never raises -- every outcome is recorded on the row instead.
    """
    db = SessionLocal()
    try:
        task = db.query(models.AssistantTask).filter(models.AssistantTask.id == task_id).first()
        if task is None:
            logger.warning("assistant task poller: task %s vanished before firing", task_id)
            return

        if assistant_service.has_pending_action(db, task.conversation_id):
            # A prior run's mutating tool call is still awaiting approval --
            # posting a new prompt now would leave a dangling tool_call_id in
            # history (same reason post_message refuses this in the
            # live-chat path). Skip this tick, don't post anything.
            _reschedule_and_release(db, task, status="skipped_pending_approval")
            return

        status = "succeeded"
        error: Optional[str] = None
        try:
            access_token = registry_credentials_service.decrypt_secret(task.service_token_encrypted)
            db.add(models.AssistantMessage(conversation_id=task.conversation_id, role="user", content=task.prompt))
            db.commit()
            asyncio.run(assistant_service.run_turn(db, task.conversation_id, task.created_by_user_id, access_token))
        except Exception as e:
            logger.exception("assistant task poller: task %s failed", task_id)
            db.rollback()
            status, error = "failed", str(e)

        task = db.query(models.AssistantTask).filter(models.AssistantTask.id == task_id).first()
        if task is not None:
            _reschedule_and_release(db, task, status=status, error=error)
    finally:
        db.close()


def _poll_once() -> None:
    db = SessionLocal()
    try:
        _reclaim_expired_leases(db)
        now = _utcnow()
        candidate_ids: List[int] = [
            row[0]
            for row in db.query(models.AssistantTask.id)
            .filter(
                models.AssistantTask.enabled.is_(True),
                models.AssistantTask.claim_status == "idle",
                models.AssistantTask.next_run_at <= now,
            )
            .all()
        ]
        for task_id in candidate_ids:
            if claim_task(db, task_id):
                _executor.submit(_fire_task, task_id)
    except Exception:
        logger.exception("assistant task poller: poll tick failed")
    finally:
        db.close()


def _poll_loop() -> None:
    while True:
        base = max(1, settings.assistant_task_poll_seconds)
        time.sleep(base + random.uniform(0, base / 2))
        _poll_once()


def start() -> None:
    """Launch the poll loop in its own daemon thread, exactly once per
    process -- called from `app/main.py`'s ASSISTANT_ENABLED-gated startup
    hook. Guarded against double-start (FastAPI startup handlers can, in
    principle, be invoked more than once in a test/reload context).
    """
    global _started
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_poll_loop, daemon=True, name="assistant-task-poller").start()
