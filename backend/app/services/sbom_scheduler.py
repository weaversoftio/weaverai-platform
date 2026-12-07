"""SBOM center full scan: every ``sbom_auto_scan_interval_hours`` (default 6h) and
on the admin's "Run now".

A full scan (1) re-imports trivy-operator SbomReports for cluster workloads when
trivy-operator is installed, (2) regenerates SBOMs for registry images on the
mutable ``latest`` tag (or that never produced one), and (3) re-checks every
document against OSV with fresh advisory data. It records how many
(advisory, package) pairs are new since the previous scan.

Production runs uvicorn with several worker processes, each starting this
scheduler. The single ``sbom_scan_state`` row is the lock: a worker only runs a
scan after an atomic conditional UPDATE flips it to ``running``; the others see
rowcount 0 and skip. A crashed worker's claim goes stale after
``STALE_AFTER`` without a heartbeat and can be re-claimed.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Set, Tuple

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.database import SessionLocal
from app.services import k8s_posture_service, sbom_secrets, sbom_service, sbom_sources, sbom_vuln_service
from app.services.security_audit_service import is_trivy_operator_installed

logger = logging.getLogger(__name__)

STATE_ID = 1
TICK_SECONDS = 60
STALE_AFTER = timedelta(minutes=30)
# First scheduled scan after a fresh install waits a little so startup work settles.
FIRST_RUN_DELAY = timedelta(minutes=2)

_start_lock = threading.Lock()
_started = False


class ScanAlreadyRunning(RuntimeError):
    pass


def interval() -> Optional[timedelta]:
    hours = settings.sbom_auto_scan_interval_hours
    return timedelta(hours=hours) if hours > 0 else None


def get_state(db: Session) -> models.SbomScanState:
    state = db.get(models.SbomScanState, STATE_ID)
    if state is not None:
        return state
    every = interval()
    state = models.SbomScanState(
        id=STATE_ID,
        status="idle",
        next_run_at=(datetime.utcnow() + FIRST_RUN_DELAY) if every else None,
    )
    db.add(state)
    try:
        db.commit()
    except IntegrityError:  # another worker created it first
        db.rollback()
        state = db.get(models.SbomScanState, STATE_ID)
        assert state is not None
    return state


def claim_run(db: Session, trigger: str) -> bool:
    """Atomically mark the scan as running; True only for the one caller that won."""
    get_state(db)
    now = datetime.utcnow()
    not_running = or_(
        models.SbomScanState.status != "running",
        models.SbomScanState.heartbeat_at.is_(None),
        models.SbomScanState.heartbeat_at < now - STALE_AFTER,
    )
    conditions = [models.SbomScanState.id == STATE_ID, not_running]
    if trigger == "scheduled":
        conditions.append(models.SbomScanState.next_run_at.is_not(None))
        conditions.append(models.SbomScanState.next_run_at <= now)
    result = db.execute(
        update(models.SbomScanState)
        .where(*conditions)
        .values(
            status="running",
            trigger=trigger,
            started_at=now,
            heartbeat_at=now,
            documents_total=0,
            documents_done=0,
            documents_failed=0,
            new_vulnerabilities=0,
            new_secrets=0,
            new_k8s_findings=0,
            error=None,
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return bool(getattr(result, "rowcount", 0) == 1)


def _finding_keys(db: Session) -> Set[Tuple[str, str, str]]:
    keys: Set[Tuple[str, str, str]] = set()
    for doc in sbom_service.list_documents(db):
        for f in sbom_service.document_findings(doc):
            keys.add((str(f.get("id") or ""), str(f.get("ecosystem") or ""), str(f.get("package") or "")))
    return keys


def _needs_regeneration(doc: models.SbomDocument) -> bool:
    if doc.source != "registry" or not doc.image_ref:
        return False
    _, _, tag = sbom_sources.split_image_ref(doc.image_ref)
    return tag == "latest" or (not doc.component_count and sbom_service.raw_file(doc) is None)


def _heartbeat(db: Session, **values: Any) -> None:
    db.execute(
        update(models.SbomScanState)
        .where(models.SbomScanState.id == STATE_ID)
        .values(heartbeat_at=datetime.utcnow(), **values)
        .execution_options(synchronize_session=False)
    )
    db.commit()


def run_full_scan() -> None:
    """Body of a claimed scan. Always releases the claim, even on failure."""
    db = SessionLocal()
    notes = []
    result = "completed"
    try:
        before = _finding_keys(db)
        secrets_before = sbom_secrets.all_fingerprints(db, include_ignored=True)
        # Fresh advisory data for this run (fix versions and severities change upstream).
        sbom_vuln_service.clear_caches()

        try:
            if is_trivy_operator_installed(db):
                sbom_sources.import_cluster_documents(db, submit=False)
        except sbom_sources.SbomSourceError as e:
            notes.append(f"Cluster import skipped: {e}")
        except Exception as e:
            logger.exception("SBOM scan: cluster import failed")
            notes.append(f"Cluster import failed: {e}")

        try:
            sbom_secrets.scan_cluster_config(db)
        except sbom_secrets.ClusterNotConnected:
            db.rollback()
        except Exception as e:
            db.rollback()
            logger.warning("SBOM scan: cluster configuration scan failed: %s", type(e).__name__)
            detail = str(e) if isinstance(e, sbom_secrets.SecretScanError) else type(e).__name__
            notes.append(f"Cluster configuration scan failed: {detail}")

        new_k8s = 0
        try:
            new_k8s = k8s_posture_service.snapshot(db).get("new_findings", 0)
        except Exception as e:
            db.rollback()
            logger.warning("SBOM scan: Kubernetes posture snapshot failed: %s", type(e).__name__)
            notes.append(f"Kubernetes permissions check failed: {type(e).__name__}")

        plan = [
            (doc.id, _needs_regeneration(doc))
            for doc in sbom_service.list_documents(db)
            if doc.source != sbom_secrets.CLUSTER_CONFIG_SOURCE  # no components to analyze
        ]
        _heartbeat(db, documents_total=len(plan))
        done = failed = 0
        for doc_id, regenerate in plan:
            ok = sbom_sources.run_document_now(doc_id, regenerate=regenerate)
            done += 1
            if ok is False:
                failed += 1
            _heartbeat(db, documents_done=done, documents_failed=failed)

        db.expire_all()
        new = len(_finding_keys(db) - before)
        # New = not seen before this run (ignored ones never count as new).
        new_secrets = len(sbom_secrets.all_fingerprints(db) - secrets_before)
        if failed and failed == len(plan):
            result = "failed"
            notes.append("Every product failed to analyze — check OSV.dev connectivity.")
        _heartbeat(db, new_vulnerabilities=new, new_secrets=new_secrets, new_k8s_findings=new_k8s)
    except Exception as e:
        logger.exception("SBOM full scan failed")
        result = "failed"
        notes.append(str(e))
    finally:
        try:
            db.rollback()
            now = datetime.utcnow()
            every = interval()
            db.execute(
                update(models.SbomScanState)
                .where(models.SbomScanState.id == STATE_ID)
                .values(
                    status="idle",
                    finished_at=now,
                    heartbeat_at=now,
                    last_result=result,
                    next_run_at=(now + every) if every else None,
                    error="\n".join(notes) or None,
                )
                .execution_options(synchronize_session=False)
            )
            db.commit()
        except Exception:
            logger.exception("SBOM scan: could not release scan state")
        db.close()


def run_now() -> None:
    """Claim a manual scan and run it on a background thread; raises
    ScanAlreadyRunning if a scan (in any worker) is in progress."""
    db = SessionLocal()
    try:
        if not claim_run(db, "manual"):
            raise ScanAlreadyRunning("A vulnerability scan is already running")
    finally:
        db.close()
    threading.Thread(target=run_full_scan, daemon=True, name="sbom-scan-manual").start()


def _tick() -> None:
    if interval() is None:
        return
    db = SessionLocal()
    try:
        state = get_state(db)
        if state.next_run_at is None and state.status != "running":
            # Schedule was off (interval 0) when the last scan finished; resume it.
            state.next_run_at = datetime.utcnow()
            db.commit()
        won = claim_run(db, "scheduled")
    except Exception:
        logger.exception("SBOM scheduler tick failed")
        won = False
    finally:
        db.close()
    if won:
        run_full_scan()


def _loop() -> None:
    while True:
        time.sleep(TICK_SECONDS + random.uniform(0, TICK_SECONDS / 2))
        _tick()


def start() -> None:
    """Launch the scheduler thread once per process (called from main.py startup)."""
    global _started
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, daemon=True, name="sbom-scheduler").start()


def state_dict(db: Session) -> Dict[str, Any]:
    state = get_state(db)
    db.refresh(state)
    every = interval()
    return {
        "status": state.status,
        "trigger": state.trigger,
        "started_at": state.started_at,
        "finished_at": state.finished_at,
        "next_run_at": state.next_run_at,
        "last_result": state.last_result,
        "interval_hours": settings.sbom_auto_scan_interval_hours,
        "schedule_enabled": every is not None,
        "documents_total": state.documents_total,
        "documents_done": state.documents_done,
        "documents_failed": state.documents_failed,
        "new_vulnerabilities": state.new_vulnerabilities,
        "new_secrets": state.new_secrets or 0,
        "new_k8s_findings": state.new_k8s_findings or 0,
        "error": state.error,
    }
