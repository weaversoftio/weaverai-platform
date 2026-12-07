"""Exercises devmcp/tools/s3.py's tool bodies directly (same style as
test_deploy.py/test_workspace.py — mcp.tool just records the function, so
calling it as a plain async function exercises identical logic).

boto3 itself is never imported here: _build_client is monkeypatched to a
fake client that records calls, so these tests don't need the real
dependency installed to verify the tool logic (credential fetch/cache,
bucket_ref parsing, workspace-path resolution) around it.
"""

import pytest
import respx

from devmcp import waip_client
from devmcp.tools import s3, workspace


class _FakeS3Client:
    def __init__(self):
        self.calls = []

    def list_objects_v2(self, **kwargs):
        self.calls.append(("list_objects_v2", kwargs))
        return {
            "Contents": [{"Key": "a.txt", "Size": 3, "LastModified": "2026-01-01"}],
            "IsTruncated": False,
        }

    def head_object(self, **kwargs):
        self.calls.append(("head_object", kwargs))
        return {
            "ContentLength": 3,
            "ContentType": "text/plain",
            "ETag": '"abc"',
            "LastModified": "2026-01-01",
            "Metadata": {},
        }

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        self.calls.append(("upload_file", filename, bucket, key, ExtraArgs))

    def download_file(self, bucket, key, filename):
        self.calls.append(("download_file", bucket, key, filename))
        with open(filename, "w") as f:
            f.write("downloaded")

    def delete_object(self, **kwargs):
        self.calls.append(("delete_object", kwargs))

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.calls.append(("generate_presigned_url", op, Params, ExpiresIn))
        return f"https://example.invalid/{Params['Key']}?op={op}&exp={ExpiresIn}"


_CREDS = {
    "namespace": "apps",
    "secret_name": "my-bucket-bucket-secret",
    "bucket_name": "my-bucket",
    "key_name": "agent",
    "access_key_id": "AKIDTEST",
    "secret_access_key": "shhh",
    "endpoint": "https://garage-api.example.invalid",
    "region": "garage",
}


@pytest.fixture(autouse=True)
def _reset_creds_cache():
    s3._creds_cache.clear()
    yield
    s3._creds_cache.clear()


@pytest.fixture
def fake_client(monkeypatch):
    client = _FakeS3Client()
    monkeypatch.setattr(s3, "_build_client", lambda creds: client)
    return client


def test_split_ref_rejects_missing_slash():
    with pytest.raises(ValueError, match="namespace/secret_name"):
        s3._split_ref("no-slash-here")


def test_split_ref_rejects_empty_parts():
    with pytest.raises(ValueError, match="invalid bucket_ref"):
        s3._split_ref("/secret")


async def test_s3_buckets_list_wraps_backend_endpoint():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/s3/buckets").respond(
            200, json=[{"namespace": "apps", "secret_name": "my-bucket-bucket-secret"}]
        )
        result = await s3.s3_buckets_list()
    assert result == [{"namespace": "apps", "secret_name": "my-bucket-bucket-secret"}]


async def test_creds_are_fetched_once_and_cached(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        await s3.s3_objects_list("apps/my-bucket-bucket-secret")
        await s3.s3_object_head("apps/my-bucket-bucket-secret", "a.txt")
    assert route.call_count == 1


async def test_objects_list_returns_keys(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_objects_list("apps/my-bucket-bucket-secret", prefix="a")
    assert result["count"] == 1
    assert result["keys"][0]["key"] == "a.txt"
    assert fake_client.calls[0][1]["Prefix"] == "a"


async def test_object_head_returns_metadata(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_object_head("apps/my-bucket-bucket-secret", "a.txt")
    assert result["size"] == 3
    assert result["content_type"] == "text/plain"


async def test_object_delete(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_object_delete("apps/my-bucket-bucket-secret", "a.txt")
    assert result == {"bucket": "my-bucket", "key": "a.txt", "deleted": True}


async def test_object_presign_rejects_unsupported_method(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        with pytest.raises(ValueError, match="unsupported method"):
            await s3.s3_object_presign("apps/my-bucket-bucket-secret", "a.txt", method="delete")


async def test_object_presign_returns_url(fake_client):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_object_presign("apps/my-bucket-bucket-secret", "a.txt", method="put", expires_sec=60)
    assert result["method"] == "put"
    assert "a.txt" in result["url"]


async def test_object_upload_reads_from_project_workspace(workspace_root, fake_ctx, fake_client):
    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "dist/app.txt", "hello", fake_ctx)

    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_object_upload(
            "proj-a", "dist/app.txt", "apps/my-bucket-bucket-secret", "app.txt", ctx=fake_ctx
        )

    assert result["bucket"] == "my-bucket"
    assert result["key"] == "app.txt"
    upload_call = fake_client.calls[0]
    assert upload_call[0] == "upload_file"
    assert upload_call[2] == "my-bucket"
    assert upload_call[3] == "app.txt"


async def test_object_upload_missing_file_raises(workspace_root, fake_ctx, fake_client):
    await workspace._ensure_checked_out_empty("proj-a")
    with pytest.raises(ValueError, match="file not found in workspace"):
        await s3.s3_object_upload(
            "proj-a", "missing.txt", "apps/my-bucket-bucket-secret", "missing.txt", ctx=fake_ctx
        )


async def test_object_upload_rejects_path_traversal(workspace_root, fake_ctx, fake_client):
    await workspace._ensure_checked_out_empty("proj-a")
    with pytest.raises(ValueError, match="escapes workspace"):
        await s3.s3_object_upload(
            "proj-a", "../../etc/passwd", "apps/my-bucket-bucket-secret", "passwd", ctx=fake_ctx
        )


async def test_object_download_writes_into_project_workspace(workspace_root, fake_ctx, fake_client):
    await workspace._ensure_checked_out_empty("proj-a")

    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/s3/buckets/apps/my-bucket-bucket-secret/credentials"
        ).respond(200, json=_CREDS)
        result = await s3.s3_object_download(
            "apps/my-bucket-bucket-secret", "app.txt", "proj-a", "downloaded/app.txt", ctx=fake_ctx
        )

    assert result["path"] == "downloaded/app.txt"
    content = await workspace.read_file("proj-a", "downloaded/app.txt", fake_ctx)
    assert content == "downloaded"
