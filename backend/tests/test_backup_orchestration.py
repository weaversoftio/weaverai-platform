"""Tests for DB-backed orchestration helpers (status sync, target selection)."""
from app import models
from app.services import backup_service as bs


class FakeCustomApi:
    """Fake CustomObjectsApi returning a canned Velero CR for get()."""

    def __init__(self, cr):
        self._cr = cr

    def get_namespaced_custom_object(self, group, version, namespace, plural, name):
        return self._cr


def _make_backup(db, **over):
    target = models.BackupStorageTarget(
        name=over.get("tname", "garage"), type="garage",
        endpoint=bs.GARAGE_ENDPOINT, bucket=bs.DEFAULT_BUCKET, region=bs.GARAGE_REGION,
        is_default=True,
    )
    db.add(target)
    db.commit()
    backup = models.AppBackup(
        app_name="n8n", namespace="platform",
        label_selector="app.kubernetes.io/instance=n8n",
        velero_backup_name=over.get("vname", "n8n-bk"), mode="fs",
        target_id=target.id, status="running",
    )
    db.add(backup)
    db.commit()
    db.refresh(backup)
    return backup


def test_sync_backup_status_completed_sets_size_and_completed_at(db):
    backup = _make_backup(db, vname="n8n-done")
    api = FakeCustomApi({
        "status": {
            "phase": "Completed",
            "completionTimestamp": "2026-06-01T09:05:00Z",
            "progress": {"totalBytes": 123456},
        }
    })
    bs.sync_backup_status(db, backup, api)
    db.refresh(backup)
    assert backup.status == "completed"
    assert backup.size_bytes == 123456
    assert backup.completed_at is not None


def test_sync_backup_status_partial_records_status(db):
    backup = _make_backup(db, vname="n8n-part", tname="g2")
    api = FakeCustomApi({"status": {"phase": "PartiallyFailed"}})
    bs.sync_backup_status(db, backup, api)
    db.refresh(backup)
    assert backup.status == "partial"


def test_sync_backup_status_failed_records_error(db):
    backup = _make_backup(db, vname="n8n-fail", tname="g3")
    api = FakeCustomApi({
        "status": {"phase": "Failed", "validationErrors": ["bsl unavailable"]}
    })
    bs.sync_backup_status(db, backup, api)
    db.refresh(backup)
    assert backup.status == "failed"
    assert "bsl unavailable" in (backup.error or "")


def test_sync_backup_status_failed_captures_failure_reason(db):
    backup = _make_backup(db, vname="n8n-fr", tname="g4")
    api = FakeCustomApi({"status": {"phase": "Failed", "failureReason": "node-agent crashed"}})
    bs.sync_backup_status(db, backup, api)
    db.refresh(backup)
    assert backup.status == "failed"
    assert "node-agent crashed" in (backup.error or "")


def test_get_default_target_returns_default(db):
    db.add(models.BackupStorageTarget(
        name="ext", type="external_s3", endpoint="https://s3", bucket="b",
        region="us-east-1", is_default=False,
    ))
    db.add(models.BackupStorageTarget(
        name="garage", type="garage", endpoint=bs.GARAGE_ENDPOINT,
        bucket=bs.DEFAULT_BUCKET, region=bs.GARAGE_REGION, is_default=True,
    ))
    db.commit()
    target = bs.get_default_target(db)
    assert target is not None
    assert target.name == "garage"
