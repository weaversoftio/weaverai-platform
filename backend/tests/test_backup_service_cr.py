"""Tests for pure Velero CR builders / parsers in backup_service.

These functions take plain data and return plain dicts (Velero CR bodies) or
strings, so they need no live cluster.
"""
from app.services import backup_service as bs


# --- label selector parsing -------------------------------------------------

def test_parse_label_selector_single():
    assert bs.parse_label_selector("app.kubernetes.io/instance=n8n") == {
        "matchLabels": {"app.kubernetes.io/instance": "n8n"}
    }


def test_parse_label_selector_multiple():
    out = bs.parse_label_selector("app.kubernetes.io/instance=gitea,tier=db")
    assert out == {"matchLabels": {"app.kubernetes.io/instance": "gitea", "tier": "db"}}


def test_parse_label_selector_empty_is_none():
    assert bs.parse_label_selector("") is None
    assert bs.parse_label_selector(None) is None


# --- backup CR --------------------------------------------------------------

def test_build_backup_cr_fs_mode():
    cr = bs.build_backup_cr(
        name="n8n-20260601-0900",
        namespace="platform",
        label_selector="app.kubernetes.io/instance=n8n",
        mode="fs",
        storage_location="garage-default",
        ttl="720h0m0s",
    )
    assert cr["apiVersion"] == "velero.io/v1"
    assert cr["kind"] == "Backup"
    assert cr["metadata"]["name"] == "n8n-20260601-0900"
    assert cr["metadata"]["namespace"] == bs.VELERO_NAMESPACE
    spec = cr["spec"]
    assert spec["includedNamespaces"] == ["platform"]
    assert spec["labelSelector"] == {"matchLabels": {"app.kubernetes.io/instance": "n8n"}}
    assert spec["defaultVolumesToFsBackup"] is True
    assert spec["storageLocation"] == "garage-default"
    assert spec["ttl"] == "720h0m0s"


def test_build_backup_cr_csi_mode():
    cr = bs.build_backup_cr(
        name="n8n-csi", namespace="platform",
        label_selector="app.kubernetes.io/instance=n8n",
        mode="csi", storage_location="garage-default",
    )
    spec = cr["spec"]
    assert spec["defaultVolumesToFsBackup"] is False
    assert spec["snapshotVolumes"] is True


def test_build_backup_cr_no_selector_backs_up_whole_namespace():
    cr = bs.build_backup_cr(
        name="all", namespace="platform", label_selector=None,
        mode="fs", storage_location="garage-default",
    )
    assert "labelSelector" not in cr["spec"]


# --- schedule CR ------------------------------------------------------------

def test_build_schedule_cr_wraps_backup_spec():
    cr = bs.build_schedule_cr(
        name="n8n-nightly", cron="0 2 * * *",
        namespace="platform", label_selector="app.kubernetes.io/instance=n8n",
        mode="fs", storage_location="garage-default", ttl="240h0m0s",
    )
    assert cr["kind"] == "Schedule"
    assert cr["metadata"]["namespace"] == bs.VELERO_NAMESPACE
    assert cr["spec"]["schedule"] == "0 2 * * *"
    template = cr["spec"]["template"]
    assert template["includedNamespaces"] == ["platform"]
    assert template["ttl"] == "240h0m0s"
    assert template["defaultVolumesToFsBackup"] is True


# --- restore CR -------------------------------------------------------------

def test_build_restore_cr_in_place():
    cr = bs.build_restore_cr(name="n8n-restore-1", backup_name="n8n-20260601-0900")
    assert cr["kind"] == "Restore"
    assert cr["metadata"]["namespace"] == bs.VELERO_NAMESPACE
    assert cr["spec"]["backupName"] == "n8n-20260601-0900"
    assert "namespaceMapping" not in cr["spec"]


def test_build_restore_cr_with_namespace_mapping():
    cr = bs.build_restore_cr(
        name="n8n-restore-2", backup_name="n8n-bk",
        namespace_mapping={"platform": "platform-staging"},
    )
    assert cr["spec"]["namespaceMapping"] == {"platform": "platform-staging"}


# --- BSL CR -----------------------------------------------------------------

def test_build_bsl_cr():
    cr = bs.build_bsl_cr(
        name="ext-s3", bucket="my-bucket", endpoint="https://s3.example.com",
        region="us-east-1", credential_secret="velero-ext-s3", credential_key="cloud",
    )
    assert cr["kind"] == "BackupStorageLocation"
    assert cr["spec"]["provider"] == "aws"
    assert cr["spec"]["objectStorage"]["bucket"] == "my-bucket"
    assert cr["spec"]["config"]["s3Url"] == "https://s3.example.com"
    assert cr["spec"]["config"]["region"] == "us-east-1"
    assert cr["spec"]["config"]["s3ForcePathStyle"] == "true"
    assert cr["spec"]["credential"]["name"] == "velero-ext-s3"
    assert cr["spec"]["credential"]["key"] == "cloud"


# --- velero phase mapping ---------------------------------------------------

def test_map_velero_phase():
    assert bs.map_velero_phase("Completed") == "completed"
    assert bs.map_velero_phase("InProgress") == "running"
    assert bs.map_velero_phase("New") == "running"
    assert bs.map_velero_phase("PartiallyFailed") == "partial"
    assert bs.map_velero_phase("Failed") == "failed"
    assert bs.map_velero_phase("FailedValidation") == "failed"
    assert bs.map_velero_phase(None) == "pending"
    assert bs.map_velero_phase("") == "pending"
