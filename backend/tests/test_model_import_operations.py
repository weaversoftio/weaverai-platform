"""Gallery import operation persistence and phase parsing."""
from datetime import datetime, timedelta, timezone

from app.services.model_import_operations import (
    HISTORY_CAP,
    cancel_operation,
    clear_history,
    create_operation,
    dismiss_operation,
    finalize_operation,
    list_history,
    list_live,
    retry_operation,
    update_operation,
)
from app.services.model_upload_service import last_import_phase


def test_last_import_phase_reads_latest_marker():
    logs = "start\nWEAVERAI_PHASE=extracting\nok\nWEAVERAI_PHASE=verifying\n"
    assert last_import_phase(logs) == "verifying"
    assert last_import_phase("no markers") is None


def test_operation_lifecycle(db):
    row = create_operation(
        db,
        target_node="gpu-1",
        gallery_model_name="qwen",
        filename="qwen.tar.gz",
        size_bytes=100,
    )
    assert row.status == "running"
    update_operation(db, row.id, phase="extracting")
    live = list_live(db)
    assert len(live) == 1
    assert live[0].phase == "extracting"
    finalize_operation(db, row.id, status="failed", error="boom")
    live = list_live(db)
    assert live[0].status == "failed"
    dismissed, node, name = retry_operation(db, row.id)
    assert dismissed.dismissed_at is not None
    assert node == "gpu-1"
    assert name == "qwen"
    assert all(op.id != row.id or op.dismissed_at for op in list_live(db))


def test_history_retention_keeps_last_50(db):
    now = datetime.now(timezone.utc)
    for i in range(HISTORY_CAP + 5):
        row = create_operation(
            db,
            target_node="n",
            gallery_model_name=f"m{i}",
            filename="x.tar.gz",
        )
        finalize_operation(db, row.id, status="completed")
        row.finished_at = now - timedelta(minutes=HISTORY_CAP + 5 - i)
        db.commit()
    # inserting another completed row prunes
    extra = create_operation(db, target_node="n", gallery_model_name="extra")
    finalize_operation(db, extra.id, status="completed")
    hist = list_history(db)
    assert len(hist) <= HISTORY_CAP


def test_clear_history_keeps_undismissed_failures(db):
    ok = create_operation(db, target_node="n", gallery_model_name="ok")
    finalize_operation(db, ok.id, status="completed")
    bad = create_operation(db, target_node="n", gallery_model_name="bad")
    finalize_operation(db, bad.id, status="failed", error="x")
    cleared = clear_history(db)
    assert cleared >= 1
    live = list_live(db)
    assert any(op.gallery_model_name == "bad" for op in live)


def test_cancel_blocked_in_finalizing(db, monkeypatch):
    row = create_operation(db, target_node="n", gallery_model_name="m")
    update_operation(db, row.id, phase="finalizing", job_name="job-1")
    monkeypatch.setattr(
        "app.services.model_upload_service.stop_import_job",
        lambda *a, **k: (True, "ok"),
    )
    try:
        cancel_operation(db, row.id, cluster_api_url="u", cluster_token="t")
        raised = False
    except Exception:
        raised = True
    assert raised


def test_dismiss_failed(db):
    row = create_operation(db, target_node="n", gallery_model_name="m")
    finalize_operation(db, row.id, status="failed", error="x")
    dismissed = dismiss_operation(db, row.id)
    assert dismissed.dismissed_at is not None
