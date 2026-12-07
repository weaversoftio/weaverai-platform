"""Tests for the backup data model and its auto-migration."""
from sqlalchemy import inspect

from app.database import engine
from app import models


def _columns(table: str):
    return {col["name"] for col in inspect(engine).get_columns(table)}


def test_backup_tables_exist_after_init():
    tables = set(inspect(engine).get_table_names())
    assert {
        "backup_storage_targets",
        "app_backups",
        "backup_schedules",
        "restore_jobs",
    } <= tables


def test_app_backup_columns():
    cols = _columns("app_backups")
    expected = {
        "id", "app_name", "namespace", "label_selector", "velero_backup_name",
        "mode", "target_id", "status", "size_bytes", "started_at",
        "completed_at", "error", "schedule_id", "is_imported", "created_at",
    }
    assert expected <= cols


def test_storage_target_columns():
    cols = _columns("backup_storage_targets")
    expected = {
        "id", "name", "type", "endpoint", "bucket", "region",
        "access_key", "secret_key", "is_default", "created_at",
    }
    assert expected <= cols


def test_can_persist_a_backup_target_and_app_backup(db):
    target = models.BackupStorageTarget(
        name="garage-default", type="garage",
        endpoint="http://garage.platform.svc:3900", bucket="weaverai-backups",
        region="garage", access_key="AK", secret_key="SK", is_default=True,
    )
    db.add(target)
    db.commit()

    backup = models.AppBackup(
        app_name="n8n", namespace="platform",
        label_selector="app.kubernetes.io/instance=n8n",
        velero_backup_name="n8n-20260601", mode="fs",
        target_id=target.id, status="pending",
    )
    db.add(backup)
    db.commit()
    db.refresh(backup)

    assert backup.id is not None
    assert backup.is_imported is False
    assert backup.status == "pending"
