from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from kubernetes.client.rest import ApiException

from app.services import app_health, k8s_memo


@pytest.fixture(autouse=True)
def _clear():
    app_health.invalidate()
    yield
    app_health.invalidate()


def pod(name, status="Running", ready="1/1", reason=None):
    return {"name": name, "status": status, "ready": ready, "reason": reason}


def test_parse_names_validates_dedupes_and_caps():
    assert app_health.parse_names("a, b,a,,c d,../x,ok-1") == ["a", "b", "ok-1"]
    assert app_health.parse_names(None) == []
    many = ",".join(f"app{i}" for i in range(200))
    assert len(app_health.parse_names(many)) == app_health.MAX_APPS


@pytest.mark.parametrize(
    "p,level",
    [
        (pod("a"), "green"),
        (pod("a", ready="1/2"), "yellow"),
        (pod("a", "Pending", "0/1"), "yellow"),
        (pod("a", "Failed", "0/1"), "red"),
        (pod("a", "Running", "0/1", "CrashLoopBackOff"), "red"),
        (pod("a", "Pending", "0/1", "ImagePullBackOff"), "red"),
        (pod("a", "Succeeded", "0/1"), "done"),
    ],
)
def test_pod_level(p, level):
    assert app_health.pod_level(p) == level


def test_summarize_pods():
    s = app_health.summarize_pods([pod("a"), pod("b"), pod("job", "Succeeded", "0/1")])
    assert s == {"ready": 2, "total": 2, "failing": 0, "level": "green", "reason": None}
    s = app_health.summarize_pods([pod("a"), pod("b", "Running", "0/1", "CrashLoopBackOff")])
    assert (s["level"], s["failing"], s["ready"], s["total"]) == ("red", 1, 1, 2)
    assert app_health.summarize_pods([pod("a", "Pending", "0/1")])["level"] == "yellow"
    assert app_health.summarize_pods([])["level"] == "unknown"


def test_summarize_pods_reports_the_top_problem():
    crash = pod("c", "Running", "0/1", "CrashLoopBackOff")
    pending = pod("p", "Pending", "0/1")
    pulling = pod("i", "Pending", "0/1", "ImagePullBackOff")
    assert app_health.summarize_pods([pod("a"), crash])["reason"] == "CrashLoopBackOff"
    # a failing pod's reason wins over a merely not-ready one
    assert app_health.summarize_pods([pending, pulling])["reason"] == "ImagePullBackOff"
    # not ready without a waiting reason: fall back to the pod status
    assert app_health.summarize_pods([pod("a"), pending])["reason"] == "Pending"
    assert app_health.summarize_pods([])["reason"] is None


def _rs(name):
    return SimpleNamespace(metadata=SimpleNamespace(name=name))


def test_memo_clients_list_each_namespace_once():
    core, apps = MagicMock(), MagicMock()
    apps.list_namespaced_replica_set.return_value = SimpleNamespace(items=[_rs("rs-1"), _rs("rs-2")])
    mc, ma = k8s_memo.memo_clients(core, apps)
    for _ in range(5):
        mc.list_namespaced_pod(namespace="apps")
        mc.list_namespaced_secret(namespace="apps", label_selector="owner=helm")
        ma.list_namespaced_deployment(namespace="apps")
        ma.list_namespaced_stateful_set(namespace="apps")
        assert ma.read_namespaced_replica_set("rs-2", namespace="apps").metadata.name == "rs-2"
    mc.list_namespaced_pod(namespace="other")
    assert core.list_namespaced_pod.call_count == 2
    assert core.list_namespaced_secret.call_count == 1
    assert apps.list_namespaced_deployment.call_count == 1
    assert apps.list_namespaced_stateful_set.call_count == 1
    assert apps.list_namespaced_replica_set.call_count == 1  # not one read per pod


def test_memo_replicaset_missing_raises_404_and_unmemoised_calls_pass_through():
    core, apps = MagicMock(), MagicMock()
    apps.list_namespaced_replica_set.return_value = SimpleNamespace(items=[])
    mc, ma = k8s_memo.memo_clients(core, apps)
    with pytest.raises(ApiException) as exc:
        ma.read_namespaced_replica_set("nope", namespace="apps")
    assert exc.value.status == 404
    mc.list_pod_for_all_namespaces(label_selector="x")
    core.list_pod_for_all_namespaces.assert_called_once_with(label_selector="x")


def test_health_summary_uses_shared_clients_isolates_failures_and_caches():
    infos = {
        "good": {"namespace": "apps", "pods": [pod("g-1")]},
        "crashy": {"namespace": "apps", "pods": [pod("c-1", "Running", "0/1", "CrashLoopBackOff")]},
    }
    seen_clients = []

    def fake_info(db, name, ns, clients=None, filter_locally=False):
        assert filter_locally is True  # bulk path filters the memoised list in-process
        seen_clients.append(clients)
        if name == "broken":
            raise RuntimeError("boom")
        return infos[name]

    cfg = {"api_url": "https://k", "token": "t"}
    with patch("app.services.cluster_service.get_current_cluster_info", return_value=cfg), \
         patch("app.services.cluster_service.get_component_deployment_info", side_effect=fake_info) as gi, \
         patch("kubernetes.client.CoreV1Api"), patch("kubernetes.client.AppsV1Api"):
        out = app_health.get_health_summary(MagicMock(), ["good", "crashy", "broken"])
        assert out["good"]["level"] == "green" and out["good"]["namespace"] == "apps"
        assert out["crashy"]["level"] == "red"
        assert out["broken"]["level"] == "unknown"  # one failure does not hide the rest
        assert len({id(c) for c in seen_clients}) == 1  # same memoised pair for every app
        assert gi.call_count == 3
        app_health.get_health_summary(MagicMock(), ["good", "crashy", "broken"])
        assert gi.call_count == 3  # served from the 10 s cache
        app_health.invalidate()
        app_health.get_health_summary(MagicMock(), ["good", "crashy", "broken"])
        assert gi.call_count == 6


def test_no_cluster_raises_value_error():
    with patch("app.services.cluster_service.get_current_cluster_info", return_value=None):
        with pytest.raises(ValueError):
            app_health.get_health_summary(MagicMock(), ["x"])


def test_task_executor_clears_health_cache():
    from app.services import task_executor

    app_health._cache[("a",)] = (1e18, {})
    with patch.object(task_executor, "_execute_task_inner", return_value=(True, "ok")):
        task_executor.execute_task({"task": "delete_release"}, {}, "u", "t", None)  # type: ignore[arg-type]
    assert not app_health._cache


def test_endpoint_returns_empty_for_no_valid_names_and_400_without_cluster():
    from fastapi import HTTPException

    from app.api import components

    assert components.components_health_summary(names="", db=MagicMock()) == {"apps": {}}
    assert components.components_health_summary(names="../,  ,;", db=MagicMock()) == {"apps": {}}
    with patch("app.services.cluster_service.get_current_cluster_info", return_value=None):
        with pytest.raises(HTTPException) as exc:
            components.components_health_summary(names="x", db=MagicMock())
    assert exc.value.status_code == 400


def _fake_pod(name, phase, ready, restarts, waiting=None):
    from datetime import datetime, timedelta, timezone

    state = SimpleNamespace(
        waiting=SimpleNamespace(reason=waiting) if waiting else None, terminated=None
    )
    cs = SimpleNamespace(ready=ready, restart_count=restarts, state=state)
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            namespace="apps",
            labels={},
            owner_references=None,
            creation_timestamp=datetime.now(timezone.utc) - timedelta(days=2),
        ),
        status=SimpleNamespace(phase=phase, reason=None, container_statuses=[cs]),
    )


def test_deployment_info_uses_injected_clients_and_reports_waiting_reason():
    from app.services import cluster_service

    core, apps = MagicMock(), MagicMock()
    all_pods = [
        _fake_pod("demo-web-1", "Running", True, 0),
        _fake_pod("demo-worker-1", "Running", False, 7, waiting="CrashLoopBackOff"),
        _fake_pod("other-1", "Running", True, 0),
    ]

    def _list_pods(namespace, label_selector=None, **_):
        # pods without standard labels: selectors match nothing -> slow path
        return SimpleNamespace(items=all_pods if label_selector is None else [])

    core.list_namespaced_pod.side_effect = _list_pods
    core.list_namespaced_secret.return_value = SimpleNamespace(items=[])
    apps.list_namespaced_deployment.return_value = SimpleNamespace(items=[])
    apps.list_namespaced_stateful_set.return_value = SimpleNamespace(items=[])
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(namespace="apps")
    cfg = {"api_url": "https://k", "token": "t"}

    with patch.object(cluster_service, "get_current_cluster_info", return_value=cfg):
        info = cluster_service.get_component_deployment_info(db, "demo", None, clients=(core, apps))

    by_name = {p["name"]: p for p in info["pods"]}
    assert set(by_name) == {"demo-web-1", "demo-worker-1"}  # "other-1" is not this app
    assert by_name["demo-web-1"]["reason"] is None
    assert by_name["demo-worker-1"]["reason"] == "CrashLoopBackOff"
    assert by_name["demo-worker-1"]["restarts"] == 7
    summary = app_health.summarize_pods(info["pods"])
    assert (summary["level"], summary["failing"], summary["ready"], summary["total"]) == ("red", 1, 1, 2)
    core.list_namespaced_pod.assert_any_call(namespace="apps")
