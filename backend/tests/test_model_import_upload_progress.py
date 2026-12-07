"""Browser-reported gallery upload progress on ModelImportOperation."""
from app.services import model_import_operations as ops_svc


def test_report_upload_progress_while_uploading(db):
    op = ops_svc.create_operation(
        db,
        target_node="gpu-1",
        gallery_model_name="qwen",
        phase="uploading",
        status="running",
        size_bytes=1000,
    )
    updated = ops_svc.report_upload_progress(db, op.id, progress_percent=42)
    assert updated.progress_percent == 42
    assert updated.phase == "uploading"


def test_report_upload_progress_ignored_after_extracting(db):
    op = ops_svc.create_operation(
        db,
        target_node="gpu-1",
        gallery_model_name="qwen",
        phase="extracting",
        status="running",
    )
    ops_svc.update_operation(db, op.id, progress_percent=10)
    updated = ops_svc.report_upload_progress(db, op.id, progress_percent=99)
    assert updated.progress_percent == 10
    assert updated.phase == "extracting"
