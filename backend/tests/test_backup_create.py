"""Tests for create_backup / create_schedule / create_restore record creation."""
import pytest

from app import models
from app.services import backup_service as bs


class FakeApi:
    """Captures created CRs; serves canned VolumeSnapshotClass + Backup gets."""

    def __init__(self, snapclasses=None):
        self.created = []
        self._snapclasses = snapclasses or []

    def create_namespaced_custom_object(self, group, version, namespace, plural, body):
        self.created.append(body)
        return body

    def list_cluster_custom_object(self, group, version, plural):
        return {"items": [{"metadata": {"name": n}} for n in self._snapclasses]}


@pytest.fixture
def target(db):
    t = models.BackupStorageTarget(
        name="garage", type="garage", endpoint=bs.GARAGE_ENDPOINT,
        bucket=bs.DEFAULT_BUCKET, region=bs.GARAGE_REGION, is_default=True,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def test_create_backup_creates_cr_and_row(db, target):
    db.add(models.InfrastructureComponent(name="n8n", version="1", namespace="platform", status="installed"))
    db.commit()
    api = FakeApi()

    backup = bs.create_backup(db, api, app_name="n8n", mode="fs")

    assert backup.id is not None
    assert backup.app_name == "n8n"
    assert backup.namespace == "platform"
    assert backup.mode == "fs"
    assert backup.status == "running"
    assert backup.target_id == target.id
    # CR was submitted to the cluster
    assert len(api.created) == 1
    cr = api.created[0]
    assert cr["kind"] == "Backup"
    assert cr["spec"]["labelSelector"] == {"matchLabels": {"app.kubernetes.io/instance": "n8n"}}
    assert backup.velero_backup_name == cr["metadata"]["name"]


def test_create_backup_csi_downgrades_to_fs_when_unavailable(db, target):
    api = FakeApi(snapclasses=[])  # no VolumeSnapshotClass
    backup = bs.create_backup(db, api, app_name="gitea", mode="csi")
    assert backup.mode == "fs"
    assert api.created[0]["spec"]["defaultVolumesToFsBackup"] is True


def test_create_backup_csi_kept_when_available(db, target):
    api = FakeApi(snapclasses=["mayastor-snap"])
    backup = bs.create_backup(db, api, app_name="gitea", mode="csi")
    assert backup.mode == "csi"
    assert api.created[0]["spec"]["snapshotVolumes"] is True


def test_create_backup_without_target_raises(db):
    api = FakeApi()
    with pytest.raises(ValueError):
        bs.create_backup(db, api, app_name="n8n", mode="fs")


def test_create_restore_creates_cr_and_row(db):
    db.add(models.AppBackup(
        app_name="n8n", namespace="platform",
        label_selector="app.kubernetes.io/instance=n8n",
        velero_backup_name="n8n-bk", mode="fs", status="completed",
    ))
    db.commit()
    api = FakeApi()

    restore = bs.create_restore(db, api, source_backup_name="n8n-bk")

    assert restore.id is not None
    assert restore.source_backup_name == "n8n-bk"
    assert restore.status == "running"
    assert api.created[0]["kind"] == "Restore"
    assert api.created[0]["spec"]["backupName"] == "n8n-bk"
    assert restore.velero_restore_name == api.created[0]["metadata"]["name"]


def test_create_schedule_creates_cr_and_row(db, target):
    db.add(models.InfrastructureComponent(name="n8n", version="1", namespace="platform", status="installed"))
    db.commit()
    api = FakeApi()

    sched = bs.create_schedule(db, api, app_name="n8n", cron="0 2 * * *", mode="fs", ttl="240h0m0s")

    assert sched.id is not None
    assert sched.cron == "0 2 * * *"
    assert sched.enabled is True
    cr = api.created[0]
    assert cr["kind"] == "Schedule"
    assert cr["spec"]["schedule"] == "0 2 * * *"
    assert sched.velero_schedule_name == cr["metadata"]["name"]
