"""Gallery ephemeral S3 path (PlatformSettings target, not backups Garage)."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import model_import_operations as ops_svc
from app.services import model_upload_service as upload_svc
from app.services import platform_settings_service as ps


def _configure_ephemeral(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ephemeral_bucket="platform-api-ephemeral",
        gallery_ephemeral_endpoint="http://garage.platform.svc:3900",
        gallery_ephemeral_public_endpoint="https://garage-api.example.com",
        gallery_ephemeral_region="us-east-1",
        gallery_ephemeral_access_key="AKIA",
        gallery_ephemeral_secret_key="SECRET",
    )


def test_capabilities_reports_ephemeral_flag(db):
    caps = upload_svc.s3_capabilities(db, "https://k8s", "token")
    assert caps["ephemeral_s3_configured"] is False
    assert "Management" in caps["ephemeral_s3_reason"]

    _configure_ephemeral(db)
    caps2 = upload_svc.s3_capabilities(db, "https://k8s", "token")
    assert caps2["ephemeral_s3_configured"] is True
    assert caps2["ephemeral_s3_reason"] == ""


def test_get_gallery_ephemeral_target_never_uses_backups_bucket(db):
    _configure_ephemeral(db)
    target = upload_svc.get_gallery_ephemeral_target(db)
    assert target.bucket == "platform-api-ephemeral"
    assert target.endpoint == "http://garage.platform.svc:3900"
    assert target.public_endpoint == "https://garage-api.example.com"
    assert target.id is None


def test_presign_gallery_creates_operation_with_object_key(db):
    _configure_ephemeral(db)

    fake_client = MagicMock()
    fake_client.generate_presigned_url.return_value = "https://signed/put"
    fake_client.create_multipart_upload.return_value = {"UploadId": "uid"}

    with patch.object(upload_svc, "_s3_client_with_endpoint", return_value=fake_client):
        with patch.object(upload_svc, "ensure_bucket_cors"):
            result = upload_svc.presign_upload(
                db,
                "https://k8s",
                "token",
                filename="model.tar.gz",
                size_bytes=1024,
                destination="gallery",
                gallery_model_name="bge-m3",
                target_node="gpu-1",
            )

    assert result["bucket"] == "platform-api-ephemeral"
    assert result["object_key"].startswith("gallery-imports/")
    assert result["operation_id"] is not None
    assert result["mode"] == "single"

    op = ops_svc.get_operation(db, result["operation_id"])
    assert op.bucket == "platform-api-ephemeral"
    assert op.object_key == result["object_key"]
    assert op.gallery_model_name == "bge-m3"
    assert op.target_node == "gpu-1"
    assert op.phase == "uploading"


def test_start_import_gallery_forces_delete_source_off(db):
    _configure_ephemeral(db)
    captured = {}

    def fake_run(args, api_url, token, stdin_data=None, **kwargs):
        captured["stdin"] = stdin_data or ""
        return True, "ok"

    with patch.object(upload_svc, "_run_kubectl", side_effect=fake_run):
        ok, msg, job_name, dest = upload_svc.start_import_job(
            db,
            "https://k8s",
            "token",
            bucket="platform-api-ephemeral",
            object_key="gallery-imports/abc/model.tar.gz",
            target_id=None,
            name="bge-m3",
            namespace="inference",
            destination_kind="gallery",
            target_node="gpu-1",
            delete_source_after_import=True,  # caller asks True; gallery must force off
        )

    assert ok is True
    assert job_name
    assert 'name: DELETE_SOURCE' in captured["stdin"] or "DELETE_SOURCE" in captured["stdin"]
    assert 'value: "0"' in captured["stdin"] or "value: '0'" in captured["stdin"] or 'value: "0"' in captured["stdin"].replace("'", '"')
    # Endpoint from ephemeral settings, not backups.
    assert "http://garage.platform.svc:3900" in captured["stdin"]


def test_sync_deletes_object_on_success_but_keeps_completed(db):
    _configure_ephemeral(db)
    op = ops_svc.create_operation(
        db,
        target_node="gpu-1",
        gallery_model_name="bge-m3",
        filename="m.tar.gz",
        job_name="model-import-bge-m3-1",
        bucket="platform-api-ephemeral",
        object_key="gallery-imports/x/m.tar.gz",
        phase="extracting",
        status="running",
    )

    job_json = '{"status": {"succeeded": 1, "failed": 0}}'

    with patch.object(
        upload_svc,
        "_run_kubectl",
        return_value=(True, job_json),
    ):
        with patch.object(
            upload_svc,
            "get_import_job_logs",
            return_value=(True, "WEAVERAI_PHASE=finalizing\n"),
        ):
            with patch.object(
                upload_svc,
                "maybe_delete_operation_object",
            ) as delete_mock:
                upload_svc.sync_live_operations_from_jobs(db, "https://k8s", "token")
                delete_mock.assert_called_once()

    refreshed = ops_svc.get_operation(db, op.id)
    assert refreshed.status == "completed"


def test_delete_failure_does_not_raise():
    db = SimpleNamespace()
    with patch.object(
        upload_svc,
        "get_gallery_ephemeral_target",
        side_effect=RuntimeError("boom"),
    ):
        # Must not raise.
        upload_svc.delete_ephemeral_object(
            db, bucket="b", object_key="k"
        )
