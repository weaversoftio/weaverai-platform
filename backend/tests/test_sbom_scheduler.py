"""SBOM center full scan: cross-worker claim, schedule timing, run bookkeeping, routes."""
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app as fastapi_app
from app.services import sbom_scheduler, sbom_sources
from tests.test_sbom_service import _token_headers


def _finding(vid: str) -> dict:
    return {"id": vid, "ecosystem": "PyPI", "package": "requests", "installed_version": "2.25.0",
            "severity": "HIGH", "aliases": [], "fix": {}}


def _doc(db, findings) -> models.SbomDocument:
    doc = models.SbomDocument(source="upload", product="p", version="1", status="ready",
                              findings_json=json.dumps(findings))
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def test_only_one_claim_wins(db):
    assert sbom_scheduler.claim_run(db, "manual") is True
    assert sbom_scheduler.claim_run(db, "manual") is False
    other = SessionLocal()  # a second worker
    try:
        assert sbom_scheduler.claim_run(other, "scheduled") is False
    finally:
        other.close()


def test_scheduled_claim_waits_for_next_run_at(db):
    state = sbom_scheduler.get_state(db)
    state.next_run_at = datetime.utcnow() + timedelta(hours=1)
    db.commit()
    assert sbom_scheduler.claim_run(db, "scheduled") is False
    state.next_run_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    assert sbom_scheduler.claim_run(db, "scheduled") is True


def test_stale_running_claim_can_be_reclaimed(db):
    assert sbom_scheduler.claim_run(db, "manual") is True
    state = sbom_scheduler.get_state(db)
    state.heartbeat_at = datetime.utcnow() - sbom_scheduler.STALE_AFTER - timedelta(minutes=1)
    db.commit()
    assert sbom_scheduler.claim_run(db, "manual") is True


def test_full_scan_counts_new_findings_and_releases_claim(db, monkeypatch):
    doc = _doc(db, [_finding("GHSA-old")])

    def fake_run(doc_id, regenerate=False):
        s = SessionLocal()
        try:
            d = s.get(models.SbomDocument, doc_id)
            d.findings_json = json.dumps([_finding("GHSA-old"), _finding("GHSA-new")])
            s.commit()
        finally:
            s.close()
        return True

    monkeypatch.setattr(sbom_sources, "run_document_now", fake_run)
    monkeypatch.setattr(sbom_scheduler, "is_trivy_operator_installed", lambda db: False)

    assert sbom_scheduler.claim_run(db, "manual") is True
    sbom_scheduler.run_full_scan()

    state = sbom_scheduler.state_dict(db)
    assert state["status"] == "idle"
    assert state["last_result"] == "completed"
    assert state["documents_total"] == 1 and state["documents_done"] == 1
    assert state["new_vulnerabilities"] == 1
    assert state["finished_at"] is not None
    assert state["next_run_at"] > state["finished_at"]  # rescheduled one interval out
    assert doc.id


def test_full_scan_all_failed_is_reported(db, monkeypatch):
    _doc(db, [])
    monkeypatch.setattr(sbom_sources, "run_document_now", lambda doc_id, regenerate=False: False)
    monkeypatch.setattr(sbom_scheduler, "is_trivy_operator_installed", lambda db: False)
    assert sbom_scheduler.claim_run(db, "manual") is True
    sbom_scheduler.run_full_scan()
    state = sbom_scheduler.state_dict(db)
    assert state["status"] == "idle"
    assert state["last_result"] == "failed"
    assert "OSV" in (state["error"] or "")


def test_scan_routes(db, monkeypatch):
    started = []
    monkeypatch.setattr(sbom_scheduler, "run_full_scan", lambda: started.append(True))
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")

    state = client.get("/api/sbom/scan", headers=admin)
    assert state.status_code == 200
    assert state.json()["schedule_enabled"] is True
    assert state.json()["interval_hours"] == 6

    resp = client.post("/api/sbom/scan", headers=admin)
    assert resp.status_code == 202
    assert resp.json()["status"] == "running"
    # run_full_scan is stubbed, so the claim stays held -> a second Run now conflicts.
    assert client.post("/api/sbom/scan", headers=admin).status_code == 409

    viewer = _token_headers(db, "viewer", "sbom-scan-viewer")
    assert client.get("/api/sbom/scan", headers=viewer).status_code == 403
    assert client.post("/api/sbom/scan", headers=viewer).status_code == 403
