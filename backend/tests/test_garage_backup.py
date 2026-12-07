"""Tests for Garage-backed backup wiring: credential discovery from the
``garage-credentials`` Secret and lazy hydration of storage targets.
"""
import base64

import pytest

from app import models
from app.services import backup_service


class _FakeSecret:
    def __init__(self, data: dict):
        # kubernetes client returns secret.data as base64-encoded str values.
        self.data = {k: base64.b64encode(v.encode()).decode() for k, v in data.items()}


class _FakeCore:
    def __init__(self, secret=None, raise_exc=False):
        self._secret = secret
        self._raise = raise_exc

    def read_namespaced_secret(self, name, namespace):
        if self._raise or self._secret is None:
            raise Exception("not found")
        return self._secret


def _patch_core(monkeypatch, fake):
    monkeypatch.setattr(backup_service, "core_api", lambda api_url, token: fake)


# --------------------------------------------------------------------------
# read_garage_credentials
# --------------------------------------------------------------------------

def test_read_garage_credentials_returns_decoded(monkeypatch):
    secret = _FakeSecret({
        "access_key": "GKtest", "secret_key": "s3cr3t",
        "endpoint": "http://garage.platform.svc:3900", "region": "us-east-1",
    })
    _patch_core(monkeypatch, _FakeCore(secret))
    creds = backup_service.read_garage_credentials("https://k8s", "tok")
    assert creds == {
        "access_key": "GKtest", "secret_key": "s3cr3t",
        "endpoint": "http://garage.platform.svc:3900", "region": "us-east-1",
    }


def test_read_garage_credentials_missing_secret(monkeypatch):
    _patch_core(monkeypatch, _FakeCore(raise_exc=True))
    assert backup_service.read_garage_credentials("https://k8s", "tok") is None


def test_read_garage_credentials_incomplete_returns_none(monkeypatch):
    _patch_core(monkeypatch, _FakeCore(_FakeSecret({"access_key": "GKtest"})))
    assert backup_service.read_garage_credentials("https://k8s", "tok") is None


# --------------------------------------------------------------------------
# hydrate_target_credentials
# --------------------------------------------------------------------------

def test_hydrate_fills_null_credentials(db, monkeypatch):
    target = models.BackupStorageTarget(
        name="garage-default", type="garage",
        endpoint=backup_service.GARAGE_ENDPOINT, bucket="weaverai-backups",
        region="us-east-1", is_default=True,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    _patch_core(monkeypatch, _FakeCore(_FakeSecret({
        "access_key": "GKlive", "secret_key": "livesecret",
        "endpoint": backup_service.GARAGE_ENDPOINT, "region": "us-east-1",
    })))
    out = backup_service.hydrate_target_credentials(db, target, "https://k8s", "tok")
    assert out.access_key == "GKlive"
    assert out.secret_key == "livesecret"


def test_hydrate_skips_when_already_set(db, monkeypatch):
    target = models.BackupStorageTarget(
        name="garage-default", type="garage", endpoint="http://x",
        bucket="b", region="us-east-1", access_key="EXISTING", secret_key="KEEP",
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    # core_api must not even be called; raise if it is.
    def _boom(*a, **k):
        raise AssertionError("core_api should not be called when creds present")

    monkeypatch.setattr(backup_service, "core_api", _boom)
    out = backup_service.hydrate_target_credentials(db, target, "https://k8s", "tok")
    assert out.access_key == "EXISTING"
    assert out.secret_key == "KEEP"


def test_hydrate_skips_non_garage_target(db, monkeypatch):
    target = models.BackupStorageTarget(
        name="ext", type="external_s3", endpoint="http://x",
        bucket="b", region="us-east-1",
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    monkeypatch.setattr(backup_service, "core_api",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should skip")))
    out = backup_service.hydrate_target_credentials(db, target, "https://k8s", "tok")
    assert out.access_key is None


# --------------------------------------------------------------------------
# ensure_default_garage_target
# --------------------------------------------------------------------------

def test_ensure_default_target_region_is_us_east_1(db):
    target = backup_service.ensure_default_garage_target(db)
    assert target.region == "us-east-1"
    assert target.bucket == backup_service.DEFAULT_BUCKET
    assert target.is_default is True


def test_ensure_default_target_hydrates_when_creds_available(db, monkeypatch):
    _patch_core(monkeypatch, _FakeCore(_FakeSecret({
        "access_key": "GKboot", "secret_key": "bootsecret",
        "endpoint": backup_service.GARAGE_ENDPOINT, "region": "us-east-1",
    })))
    target = backup_service.ensure_default_garage_target(db, "https://k8s", "tok")
    assert target.access_key == "GKboot"
    assert target.secret_key == "bootsecret"
