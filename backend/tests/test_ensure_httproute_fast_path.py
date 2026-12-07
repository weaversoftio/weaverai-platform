from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api import component_helpers as ch
from app.services import httproute_reapply


@pytest.fixture(autouse=True)
def _reset():
    httproute_reapply.reset()
    yield
    httproute_reapply.reset()


def _call(read_results, apply_result=(True, "", True)):
    """Run the helper with the cluster/catalog layers faked.

    read_results: list returned in order by read_ui_hostname_read_only.
    """
    component = SimpleNamespace(
        namespace="apps", ui_httproute_name="r", httproute_hostname="old.example.com"
    )
    db = MagicMock()
    reads = MagicMock(side_effect=read_results)
    apply = MagicMock(return_value=apply_result)
    scheduled = []

    def fake_schedule(key, fn):
        scheduled.append((key, fn))
        return True

    with patch.object(ch.component_service, "get_component_or_reconcile", return_value=component), \
         patch.object(ch, "get_current_cluster_info", return_value={"api_url": "u", "token": "t"}), \
         patch.object(ch.component_service, "resolve_component_dir", return_value=None), \
         patch("app.services.httproute_service.read_ui_hostname_read_only", reads), \
         patch.object(ch, "apply_catalog_httproute_yaml_if_configured", apply), \
         patch.object(ch.httproute_reapply, "schedule", fake_schedule):
        try:
            out = ch.ensure_httproute_read_only_helper(
                name="app",
                component_type="components",
                request=MagicMock(),
                db=db,
                get_variables_func=lambda n: {"has_ui": True},
                build_ui_url=lambda c, r: {"url": f"https://{c.httproute_hostname}"},
            )
        except HTTPException as exc:
            out = exc
    return out, component, reads, apply, scheduled


def test_resolving_route_returns_without_synchronous_apply():
    out, component, reads, apply, scheduled = _call([("new.example.com", None, None)])
    assert out == {"url": "https://new.example.com"}
    assert component.httproute_hostname == "new.example.com"
    assert reads.call_count == 1
    apply.assert_not_called()  # the slow kubectl apply is not on the request path
    assert [k for k, _ in scheduled] == [("components", "app")]


def test_background_job_runs_the_apply():
    _, _, _, _apply_on_request_path, scheduled = _call([("h.example.com", None, None)])
    bg_apply = MagicMock(return_value=(True, "", True))
    with patch.object(ch, "apply_catalog_httproute_yaml_if_configured", bg_apply), \
         patch("app.database.SessionLocal") as sl:
        scheduled[0][1]()
    bg_apply.assert_called_once()
    assert bg_apply.call_args.args[:2] == ("app", "components")
    sl.return_value.close.assert_called_once()


def test_missing_route_applies_then_rereads():
    out, _, reads, apply, scheduled = _call(
        [(None, "not_found", "nope"), ("made.example.com", None, None)]
    )
    assert out == {"url": "https://made.example.com"}
    assert reads.call_count == 2
    apply.assert_called_once()
    assert scheduled == []


def test_missing_route_and_failed_apply_surfaces_apply_error():
    out, *_ = _call(
        [(None, "not_found", "nope"), (None, "not_found", "nope")],
        apply_result=(False, "apply exploded", True),
    )
    assert isinstance(out, HTTPException)
    assert out.status_code == 500 and "apply exploded" in out.detail


def test_cooldown_limits_background_runs():
    ran = []
    assert httproute_reapply.schedule(("components", "x"), lambda: ran.append(1)) is True
    assert httproute_reapply.schedule(("components", "x"), lambda: ran.append(2)) is False
    assert httproute_reapply.schedule(("components", "y"), lambda: None) is True


def test_background_exception_does_not_propagate_and_frees_slot():
    import threading

    done = threading.Event()

    def boom():
        try:
            raise RuntimeError("x")
        finally:
            done.set()

    assert httproute_reapply.schedule(("components", "z"), boom) is True
    assert done.wait(2)
    with httproute_reapply._lock:
        # allow the worker's finally to run
        pass
    for _ in range(50):
        if ("components", "z") not in httproute_reapply._in_flight:
            break
        threading.Event().wait(0.02)
    assert ("components", "z") not in httproute_reapply._in_flight
