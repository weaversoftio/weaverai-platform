"""Plain-language diagnosis of why a pod is not ready, from its status and events."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
from kubernetes.client.rest import ApiException

from app.services import pod_diagnosis as pd


def ts(minute):
    return datetime(2026, 10, 9, 12, minute, tzinfo=timezone.utc)


def cstatus(name="app", waiting=None, terminated=None, running=False, ready=False, restarts=0, image="img:1"):
    state = NS(
        waiting=NS(reason=waiting[0], message=waiting[1]) if waiting else None,
        terminated=NS(reason=terminated[0], message=terminated[1], exit_code=terminated[2]) if terminated else None,
        running=NS(started_at=ts(0)) if running else None,
    )
    return NS(name=name, ready=ready, restart_count=restarts, image=image, state=state)


def pod(phase="Pending", containers=(), conditions=(), init=(), reason=None):
    return NS(
        metadata=NS(name="p-1", namespace="apps"),
        status=NS(
            phase=phase,
            reason=reason,
            conditions=[NS(type=t, status=s, reason=r, message=m) for t, s, r, m in conditions],
            container_statuses=list(containers),
            init_container_statuses=list(init),
        ),
    )


def event(reason, message, minute, type_="Warning", count=1):
    return NS(
        type=type_, reason=reason, message=message, count=count,
        last_timestamp=ts(minute), event_time=None,
        metadata=NS(creation_timestamp=ts(minute)),
    )


def test_image_pull_failure_is_explained_with_the_image_and_a_fix():
    p = pod(containers=[cstatus(waiting=("ImagePullBackOff", "Back-off pulling image \"reg/app:9\""), image="reg/app:9")])
    d = pd.build_pod_diagnosis(p, [event("Failed", "Failed to pull image reg/app:9: not found", 5)])
    assert d["headline"] == "Can't pull the image"
    assert "reg/app:9" in d["detail"]
    assert "credentials" in d["hint"].lower()
    assert d["reason"] == "ImagePullBackOff"
    assert d["containers"][0]["state"] == "waiting"
    assert d["events"][0]["reason"] == "Failed"


def test_unschedulable_for_memory_uses_the_scheduler_message():
    msg = "0/3 nodes are available: 3 Insufficient memory."
    p = pod(conditions=[("PodScheduled", "False", "Unschedulable", msg)])
    d = pd.build_pod_diagnosis(p, [])
    assert d["headline"] == "No node can run this pod yet"
    assert d["detail"] == msg
    assert "memory" in d["hint"].lower()
    assert d["reason"] == "Unschedulable"


@pytest.mark.parametrize(
    "message,expected",
    [
        ("0/3 nodes are available: 3 node(s) had untolerated taint {gpu: true}.", "taint"),
        ("0/3 nodes are available: 3 node(s) didn't match Pod's node affinity/selector.", "selector"),
        ("0/3 nodes are available: pod has unbound immediate PersistentVolumeClaims.", "storage"),
        ("0/3 nodes are available: 3 Insufficient cpu.", "cpu"),
    ],
)
def test_scheduling_hints(message, expected):
    p = pod(conditions=[("PodScheduled", "False", "Unschedulable", message)])
    assert expected in pd.build_pod_diagnosis(p, [])["hint"].lower()


def test_crash_loop_points_to_the_logs():
    p = pod(phase="Running", containers=[cstatus(waiting=("CrashLoopBackOff", "back-off 5m"), restarts=7)])
    d = pd.build_pod_diagnosis(p, [])
    assert d["headline"] == "The container keeps crashing"
    assert "logs" in d["hint"].lower()
    assert d["containers"][0]["restart_count"] == 7


def test_out_of_memory_kill():
    p = pod(phase="Running", containers=[cstatus(terminated=("OOMKilled", None, 137))])
    d = pd.build_pod_diagnosis(p, [])
    assert d["headline"] == "The container ran out of memory"
    assert "memory" in d["hint"].lower()


def test_missing_config_is_called_out():
    p = pod(containers=[cstatus(waiting=("CreateContainerConfigError", 'secret "db" not found'))])
    d = pd.build_pod_diagnosis(p, [])
    assert d["headline"] == "The container can't be created"
    assert 'secret "db" not found' in d["detail"]


def test_a_failing_init_container_wins_over_the_main_container():
    p = pod(
        init=[cstatus("migrate", waiting=("CrashLoopBackOff", None))],
        containers=[cstatus(waiting=("PodInitializing", None))],
    )
    assert pd.build_pod_diagnosis(p, [])["headline"] == "The container keeps crashing"


def test_healthy_pod_reports_no_problem():
    p = pod(phase="Running", containers=[cstatus(running=True, ready=True)],
            conditions=[("Ready", "True", None, None)])
    d = pd.build_pod_diagnosis(p, [])
    assert d["headline"] == "No problem found"
    assert d["hint"] is None


def test_falls_back_to_the_latest_warning_event():
    p = pod(containers=[cstatus(waiting=("Mystery", None))])
    d = pd.build_pod_diagnosis(p, [event("Odd", "old thing", 1), event("Weird", "newest thing", 9)])
    assert d["headline"] == "Kubernetes reports a problem"
    assert d["detail"] == "newest thing"


def test_events_are_newest_first_capped_and_tolerate_missing_fields():
    evs = [event("E%d" % i, "m%d" % i, i) for i in range(30)]
    evs.append(NS(type="Normal", reason="Odd", message=None, count=None, last_timestamp=None,
                  event_time=None, metadata=NS(creation_timestamp=None)))
    out = pd.build_pod_diagnosis(pod(), evs)["events"]
    assert len(out) == pd.MAX_EVENTS
    assert out[0]["reason"] == "E29" and out[0]["last_seen"].startswith("2026-10-09T12:29")
    assert all(e["count"] >= 1 for e in out)


def test_fetch_reads_the_pod_and_only_its_events():
    v1 = MagicMock()
    v1.read_namespaced_pod.return_value = pod()
    v1.list_namespaced_event.return_value = NS(items=[event("Failed", "boom", 3)])
    d = pd.fetch_pod_diagnosis(v1, "apps", "p-1")
    v1.read_namespaced_pod.assert_called_once_with(name="p-1", namespace="apps")
    kwargs = v1.list_namespaced_event.call_args.kwargs
    assert kwargs["namespace"] == "apps"
    assert "involvedObject.name=p-1" in kwargs["field_selector"]
    assert d["pod"] == "p-1" and d["namespace"] == "apps"


def test_fetch_survives_an_events_failure():
    v1 = MagicMock()
    v1.read_namespaced_pod.return_value = pod(conditions=[("PodScheduled", "False", "Unschedulable", "no nodes")])
    v1.list_namespaced_event.side_effect = ApiException(status=403)
    d = pd.fetch_pod_diagnosis(v1, "apps", "p-1")
    assert d["events"] == [] and d["headline"] == "No node can run this pod yet"


# ---- helper: client wiring and error mapping -------------------------------------

from app.api import component_helpers as ch  # noqa: E402


def _patch_cluster(monkeypatch, v1):
    monkeypatch.setattr(ch, "get_current_cluster_info", lambda db: {"api_url": "https://k", "token": "t"})
    monkeypatch.setattr("kubernetes.client.CoreV1Api", lambda api_client=None: v1)


def test_helper_returns_the_diagnosis_for_the_given_namespace(monkeypatch):
    v1 = MagicMock()
    v1.read_namespaced_pod.return_value = pod(containers=[cstatus(waiting=("ImagePullBackOff", "x"))])
    v1.list_namespaced_event.return_value = NS(items=[])
    _patch_cluster(monkeypatch, v1)
    out = ch.get_pod_diagnosis_helper("teamboard", "p-1", "apps", db=None)
    assert out["headline"] == "Can't pull the image" and out["namespace"] == "apps"


def test_helper_maps_a_missing_pod_to_404(monkeypatch):
    v1 = MagicMock()
    v1.read_namespaced_pod.side_effect = ApiException(status=404, reason="Not Found")
    _patch_cluster(monkeypatch, v1)
    with pytest.raises(ch.HTTPException) as e:
        ch.get_pod_diagnosis_helper("teamboard", "gone", "apps", db=None)
    assert e.value.status_code == 404


def test_helper_requires_a_connected_cluster(monkeypatch):
    monkeypatch.setattr(ch, "get_current_cluster_info", lambda db: None)
    with pytest.raises(ch.HTTPException) as e:
        ch.get_pod_diagnosis_helper("teamboard", "p-1", "apps", db=None)
    assert e.value.status_code == 400
