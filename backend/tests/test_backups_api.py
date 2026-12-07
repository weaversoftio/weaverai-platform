"""API-layer tests for the backups router using FastAPI TestClient.

Auth dependencies are overridden and cluster-touching service calls are
monkeypatched, so no live cluster is required.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import models
from app.services import backup_service


@pytest.fixture
def client(db, monkeypatch):
    # RBAC middleware is the only auth enforcement left on these routes now
    # (no per-route Depends override needed). Settings.authz_disabled() reads
    # the env live per request, hence monkeypatch.setenv.
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    # Seed a connected cluster so credential lookups succeed.
    db.add(models.Cluster(name="dev", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.commit()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_create_and_list_targets(client):
    resp = client.post("/api/backups/targets", json={
        "name": "garage-default", "type": "garage",
        "endpoint": backup_service.GARAGE_ENDPOINT, "bucket": "weaverai-backups",
        "region": "garage", "is_default": True,
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "garage-default"

    resp = client.get("/api/backups/targets")
    assert resp.status_code == 200
    assert len(resp.json()) == 1


def test_duplicate_target_rejected(client):
    payload = {"name": "dup", "type": "garage", "endpoint": "http://x", "bucket": "b", "region": "garage"}
    assert client.post("/api/backups/targets", json=payload).status_code == 200
    assert client.post("/api/backups/targets", json=payload).status_code == 409


def test_list_backups_empty(client):
    resp = client.get("/api/backups")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_missing_backup_404(client):
    assert client.get("/api/backups/999").status_code == 404


def test_create_backup_endpoint(client, db, monkeypatch):
    def fake_start_backup(db, api_url, token, app_name, mode, target_id):
        backup = models.AppBackup(
            app_name=app_name, namespace="platform",
            velero_backup_name=f"{app_name}-test", mode=mode, status="running",
        )
        db.add(backup)
        db.commit()
        db.refresh(backup)
        return backup

    monkeypatch.setattr(backup_service, "start_backup", fake_start_backup)
    # S3-readiness probe makes a real cluster call; stub it (no cluster in tests).
    monkeypatch.setattr(backup_service, "is_s3_ready", lambda api_url, token, **kwargs: (True, "ok"))
    resp = client.post("/api/backups", json={"app_name": "n8n", "mode": "fs"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["app_name"] == "n8n"
    assert body["status"] == "running"


def test_capabilities_endpoint(client, monkeypatch):
    monkeypatch.setattr(backup_service, "velero_installed", lambda u, t: True)
    monkeypatch.setattr(backup_service, "custom_api", lambda u, t: object())
    monkeypatch.setattr(backup_service, "detect_volume_snapshot_classes", lambda api: ["mayastor-snap"])

    resp = client.get("/api/backups/capabilities")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["velero_installed"] is True
    assert body["csi_available"] is True
    assert body["volume_snapshot_classes"] == ["mayastor-snap"]


def test_create_restore_endpoint(client, db, monkeypatch):
    def fake_start_restore(db, api_url, token, source_backup_name, target_namespace, mode, target_cluster_id):
        restore = models.RestoreJob(
            source_backup_name=source_backup_name, velero_restore_name="r-1",
            mode=mode, status="running",
        )
        db.add(restore)
        db.commit()
        db.refresh(restore)
        return restore

    monkeypatch.setattr(backup_service, "start_restore", fake_start_restore)
    resp = client.post("/api/restores", json={"source_backup_name": "n8n-bk", "mode": "in_place"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["source_backup_name"] == "n8n-bk"


def test_create_backup_no_cluster_returns_400(db, monkeypatch):
    # No connected cluster seeded here — hence not using the `client` fixture.
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    c = TestClient(app)
    resp = c.post("/api/backups", json={"app_name": "n8n", "mode": "fs"})
    assert resp.status_code == 400
