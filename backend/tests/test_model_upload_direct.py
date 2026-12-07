"""Direct gallery archive import (no S3) helpers."""
from app.services import model_upload_service as upload_svc


def test_gallery_archive_filename_extensions():
    assert upload_svc._is_gallery_archive_filename("model.tar.gz")
    assert upload_svc._is_gallery_archive_filename("model.tgz")
    assert upload_svc._is_gallery_archive_filename("model.tar")
    assert upload_svc._is_gallery_archive_filename("model.zip")
    assert not upload_svc._is_gallery_archive_filename("model.bin")
    assert not upload_svc._is_gallery_archive_filename("")


WEBSOCKET_NOISE = """E0903 16:53:23.295935 21892 websocket.go:514] Websocket Ping failed: write tcp [::1]:63375->[::1]:6443: i/o timeout
E0903 16:53:23.521032 21892 v2.go:167] "Unhandled Error" err="next reader: read tcp [::1]:63375->[::1]:6443: i/o timeout"
error: error reading from error stream: next reader: read tcp [::1]:63375->[::1]:6443: i/o timeout"""


def test_transfer_error_explains_dropped_api_connection():
    msg = upload_svc.explain_archive_transfer_error(WEBSOCKET_NOISE, 3 * 1024**3)
    assert "connection to the Kubernetes API dropped" in msg
    assert "nothing was staged" in msg
    assert "3.0 GiB" in msg
    assert "websocket.go" not in msg
    assert "i/o timeout" not in msg


def test_transfer_error_explains_full_disk():
    msg = upload_svc.explain_archive_transfer_error(
        "tar: write error: no space left on device"
    )
    assert "out of disk space" in msg


def test_transfer_error_explains_timeout():
    msg = upload_svc.explain_archive_transfer_error("Command timed out")
    assert "timed out" in msg.lower()


def test_transfer_error_handles_empty_output():
    assert upload_svc.explain_archive_transfer_error("") == (
        "Could not copy the archive to the import pod on the node."
    )


def test_pod_startup_problem_detects_image_pull_failure():
    pod = {
        "status": {
            "phase": "Pending",
            "containerStatuses": [
                {
                    "state": {
                        "waiting": {
                            "reason": "ImagePullBackOff",
                            "message": "manifest unknown",
                        }
                    }
                }
            ],
        }
    }
    problem = upload_svc._pod_startup_problem(pod)
    assert problem is not None
    assert "image could not be pulled" in problem
    assert "manifest unknown" in problem


def test_pod_startup_problem_detects_unschedulable():
    pod = {
        "status": {
            "phase": "Pending",
            "conditions": [
                {"reason": "Unschedulable", "message": "0/1 nodes are available"}
            ],
        }
    }
    problem = upload_svc._pod_startup_problem(pod)
    assert problem is not None
    assert "could not be scheduled" in problem


def test_pod_startup_problem_none_while_starting_normally():
    pod = {
        "status": {
            "phase": "Pending",
            "containerStatuses": [
                {"state": {"waiting": {"reason": "ContainerCreating"}}}
            ],
        }
    }
    assert upload_svc._pod_startup_problem(pod) is None


def test_last_import_phase_and_progress_from_job_logs():
    logs = (
        "WEAVERAI_PHASE=extracting\n"
        "WEAVERAI_PROGRESS=10\n"
        "WEAVERAI_PROGRESS=42\n"
        "WEAVERAI_PHASE=verifying\n"
    )
    assert upload_svc.last_import_phase(logs) == "verifying"
    assert upload_svc.last_import_progress(logs) == 42


def test_start_gallery_accepts_wait_for_completion_flag():
    import inspect

    sig = inspect.signature(upload_svc.start_gallery_direct_archive_import)
    assert "wait_for_completion" in sig.parameters
    assert sig.parameters["wait_for_completion"].default is True
