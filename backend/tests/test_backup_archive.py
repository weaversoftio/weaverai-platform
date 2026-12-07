"""Tests for .weaverbackup archive pack/unpack and S3 download/import."""
import io

import pytest

from app.services import backup_service as bs


class FakeS3:
    """Minimal in-memory stand-in for a boto3 S3 client."""

    def __init__(self):
        self.store: dict = {}  # (bucket, key) -> bytes

    def put_object(self, Bucket, Key, Body):
        data = Body.read() if hasattr(Body, "read") else Body
        self.store[(Bucket, Key)] = data
        return {}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.store[(Bucket, Key)])}

    def list_objects_v2(self, Bucket, Prefix=""):
        contents = [
            {"Key": k, "Size": len(v)}
            for (b, k), v in self.store.items()
            if b == Bucket and k.startswith(Prefix)
        ]
        return {"Contents": contents} if contents else {}


def test_velero_backup_prefix():
    assert bs.velero_backup_prefix("n8n-bk") == "backups/n8n-bk/"


def test_pack_unpack_roundtrip():
    objects = {
        "backups/n8n-bk/velero-backup.json": b'{"kind":"Backup"}',
        "backups/n8n-bk/n8n-bk.tar.gz": b"\x1f\x8bbinary",
    }
    data = bs.pack_objects(objects)
    assert isinstance(data, bytes) and len(data) > 0
    assert bs.unpack_objects(data) == objects


def test_download_backup_archive_collects_prefix():
    s3 = FakeS3()
    s3.put_object(Bucket="weaverai-backups", Key="backups/n8n-bk/meta.json", Body=b"meta")
    s3.put_object(Bucket="weaverai-backups", Key="backups/n8n-bk/data.tar.gz", Body=b"data")
    s3.put_object(Bucket="weaverai-backups", Key="backups/other/x", Body=b"x")  # different backup

    data = bs.download_backup_archive(s3, "weaverai-backups", "n8n-bk")
    objects = bs.unpack_objects(data)

    assert set(objects.keys()) == {
        "backups/n8n-bk/meta.json", "backups/n8n-bk/data.tar.gz",
    }
    assert objects["backups/n8n-bk/meta.json"] == b"meta"


def test_download_missing_backup_raises():
    s3 = FakeS3()
    with pytest.raises(FileNotFoundError):
        bs.download_backup_archive(s3, "weaverai-backups", "does-not-exist")


def test_import_backup_archive_restores_objects_and_returns_name():
    objects = {
        "backups/imported-bk/velero-backup.json": b"{}",
        "backups/imported-bk/data": b"payload",
    }
    archive = bs.pack_objects(objects)

    s3 = FakeS3()
    name = bs.import_backup_archive(s3, "weaverai-backups", archive)

    assert name == "imported-bk"
    assert s3.store[("weaverai-backups", "backups/imported-bk/data")] == b"payload"


def test_import_then_download_roundtrips_through_s3():
    objects = {"backups/bk/a": b"1", "backups/bk/b": b"2"}
    s3 = FakeS3()
    bs.import_backup_archive(s3, "weaverai-backups", bs.pack_objects(objects))
    out = bs.unpack_objects(bs.download_backup_archive(s3, "weaverai-backups", "bk"))
    assert out == objects
