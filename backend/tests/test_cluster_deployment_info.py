from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from kubernetes.client.rest import ApiException

from app.services import cluster_service


def _pod(name, labels=None, owner=None, phase="Running"):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            namespace="apps",
            labels=labels or {},
            owner_references=owner or [],
            creation_timestamp=None,
        ),
        status=SimpleNamespace(phase=phase, reason=None, container_statuses=[]),
    )


def _db(namespace="apps"):
    comp = SimpleNamespace(namespace=namespace)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = comp
    return db


def _clients(pods_by_selector=None, all_pods=(), deployments=(), statefulsets=()):
    """Fake (core, apps) pair. list_namespaced_pod honours label_selector."""
    core, apps = MagicMock(), MagicMock()

    def list_pods(namespace, label_selector=None, **_):
        if label_selector is None:
            return SimpleNamespace(items=list(all_pods))
        return SimpleNamespace(items=list((pods_by_selector or {}).get(label_selector, [])))

    core.list_namespaced_pod.side_effect = list_pods
    core.list_namespaced_secret.return_value = SimpleNamespace(items=[])
    apps.list_namespaced_deployment.return_value = SimpleNamespace(items=list(deployments))
    apps.list_namespaced_stateful_set.return_value = SimpleNamespace(items=list(statefulsets))
    apps.read_namespaced_replica_set.side_effect = ApiException(status=404)
    return core, apps


CLUSTER = {"api_url": "https://k", "token": "t"}


def test_build_memo_clients_is_fresh_per_call():
    from app.services import app_health

    with patch.object(cluster_service, "get_current_cluster_info", return_value=CLUSTER):
        a = app_health.build_memo_clients(MagicMock())
        b = app_health.build_memo_clients(MagicMock())
    assert a[0] is not b[0]
    assert a[0]._store is not b[0]._store


def _info(clients, name="acmeops"):
    with patch.object(cluster_service, "get_current_cluster_info", return_value=CLUSTER):
        return cluster_service.get_component_deployment_info(_db(), name, None, clients=clients)


def test_fast_path_uses_label_selector_and_skips_slow_lookups():
    app = _pod("acmeops-5f74-q7x9r", {"app.kubernetes.io/instance": "acmeops"})
    pg = _pod("acmeops-postgresql-0", {"app.kubernetes.io/instance": "acmeops"})
    core, apps = _clients({"app.kubernetes.io/instance=acmeops": [app, pg]})
    out = _info((core, apps))
    assert [p["name"] for p in out["pods"]] == ["acmeops-5f74-q7x9r", "acmeops-postgresql-0"]
    assert out["namespace"] == "apps"
    # never listed the whole namespace, never touched Helm secrets or ReplicaSets
    assert all(c.kwargs.get("label_selector") for c in core.list_namespaced_pod.call_args_list)
    core.list_namespaced_secret.assert_not_called()
    apps.read_namespaced_replica_set.assert_not_called()


def test_fast_path_dedupes_pods_matched_by_several_selectors():
    p = _pod("acmeops-1", {"app.kubernetes.io/instance": "acmeops", "app": "acmeops"})
    core, apps = _clients({
        "app.kubernetes.io/instance=acmeops": [p],
        "app=acmeops": [p],
    })
    assert len(_info((core, apps))["pods"]) == 1


def test_falls_back_to_slow_path_when_no_labels_match():
    # no standard labels at all; matched only by the legacy name-prefix strategy
    p = _pod("acmeops-abc-xyz")
    core, apps = _clients(pods_by_selector={}, all_pods=[p, _pod("other-1")])
    out = _info((core, apps))
    assert [x["name"] for x in out["pods"]] == ["acmeops-abc-xyz"]


def test_selector_api_error_falls_back_to_slow_path():
    p = _pod("acmeops-abc-xyz")
    core, apps = _clients(all_pods=[p])
    real = core.list_namespaced_pod.side_effect

    def boom(namespace, label_selector=None, **kw):
        if label_selector:
            raise ApiException(status=403)
        return real(namespace, label_selector=None)

    core.list_namespaced_pod.side_effect = boom
    assert [x["name"] for x in _info((core, apps))["pods"]] == ["acmeops-abc-xyz"]


def test_selector_is_exact_so_prefixed_app_is_not_included():
    # the API server filters by exact label value; the fake does too
    core, apps = _clients({"app.kubernetes.io/instance=app": [_pod("app-1")]})
    out = _info((core, apps), name="app")
    assert [p["name"] for p in out["pods"]] == ["app-1"]
    selectors = [c.kwargs["label_selector"] for c in core.list_namespaced_pod.call_args_list]
    assert "app.kubernetes.io/instance=app-ui" not in selectors


def _workload(name, labels=None):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels or {}),
        status=SimpleNamespace(conditions=[]),
    )


def test_partly_labelled_app_falls_back_so_sibling_release_pods_are_kept():
    # release "dcs" labels instance=dcs; release "dcs-api" labels instance=<namespace>
    admin = _pod("dcs-admin-1", {"app.kubernetes.io/instance": "dcs"})
    api = _pod(
        "dcs-api-x1-y2",
        {"app.kubernetes.io/instance": "platform"},
        owner=[SimpleNamespace(kind="ReplicaSet", name="dcs-api-x1")],
    )
    core, apps = _clients(
        {"app.kubernetes.io/instance=dcs": [admin]},
        all_pods=[admin, api, _pod("other-1")],
        deployments=[_workload("dcs-admin"), _workload("dcs-api")],
    )
    apps.read_namespaced_replica_set.side_effect = None
    apps.read_namespaced_replica_set.return_value = SimpleNamespace(
        metadata=SimpleNamespace(
            owner_references=[SimpleNamespace(kind="Deployment", name="dcs-api")]
        )
    )
    out = _info((core, apps), name="dcs")
    assert sorted(p["name"] for p in out["pods"]) == ["dcs-admin-1", "dcs-api-x1-y2"]


def test_complete_fast_path_does_not_fall_back():
    a = _pod("dcs-admin-5f-q1", {"app.kubernetes.io/instance": "dcs"})
    b = _pod("dcs-db-0", {"app.kubernetes.io/instance": "dcs"})
    core, apps = _clients(
        {"app.kubernetes.io/instance=dcs": [a, b]},
        deployments=[_workload("dcs-admin")],
        statefulsets=[_workload("dcs-db")],
    )
    out = _info((core, apps), name="dcs")
    assert len(out["pods"]) == 2
    core.list_namespaced_secret.assert_not_called()
    assert all(c.kwargs.get("label_selector") for c in core.list_namespaced_pod.call_args_list)


def test_workload_listing_error_falls_back_to_slow_path():
    p = _pod("acmeops-abc-xyz", {"app.kubernetes.io/instance": "acmeops"})
    core, apps = _clients({"app.kubernetes.io/instance=acmeops": [p]}, all_pods=[p])
    apps.list_namespaced_stateful_set.side_effect = ApiException(status=403)
    out = _info((core, apps))
    assert [x["name"] for x in out["pods"]] == ["acmeops-abc-xyz"]
    core.list_namespaced_secret.assert_called()  # slow path ran


def test_filter_locally_never_sends_label_selector():
    app = _pod("acmeops-1", {"app.kubernetes.io/instance": "acmeops"})
    other = _pod("other-1", {"app.kubernetes.io/instance": "other"})
    core, apps = _clients(all_pods=[app, other])
    with patch.object(cluster_service, "get_current_cluster_info", return_value=CLUSTER):
        out = cluster_service.get_component_deployment_info(
            _db(), "acmeops", None, clients=(core, apps), filter_locally=True
        )
    assert [p["name"] for p in out["pods"]] == ["acmeops-1"]
    assert all(not c.kwargs.get("label_selector") for c in core.list_namespaced_pod.call_args_list)


def test_filter_locally_lists_pods_once_per_namespace_across_apps():
    from app.services import k8s_memo

    pods = [
        _pod("alpha-1", {"app.kubernetes.io/instance": "alpha"}),
        _pod("beta-1", {"app.kubernetes.io/instance": "beta"}),
    ]
    real_core, real_apps = _clients(all_pods=pods)
    memo = k8s_memo.memo_clients(real_core, real_apps)
    with patch.object(cluster_service, "get_current_cluster_info", return_value=CLUSTER):
        for name in ("alpha", "beta"):
            out = cluster_service.get_component_deployment_info(
                _db(), name, None, clients=memo, filter_locally=True
            )
            assert [p["name"] for p in out["pods"]] == [f"{name}-1"]
    assert real_core.list_namespaced_pod.call_count == 1


def test_release_name_alias_matches_renamed_helm_instance():
    """Catalog id legacy-app, live Helm instance/pods named renamed-app."""
    api = _pod("renamed-app-api-abc", {"app.kubernetes.io/instance": "renamed-app"})
    pg = _pod("renamed-app-state-postgres-0", {"app.kubernetes.io/instance": "renamed-app"})
    core, apps = _clients(
        {"app.kubernetes.io/instance=renamed-app": [api, pg]},
        deployments=[_workload("renamed-app-api")],
        statefulsets=[_workload("renamed-app-state-postgres")],
    )
    with patch.object(
        cluster_service, "_pod_search_names", return_value=["legacy-app", "renamed-app"]
    ):
        out = _info((core, apps), name="legacy-app")
    names = sorted(p["name"] for p in out["pods"])
    assert names == ["renamed-app-api-abc", "renamed-app-state-postgres-0"]
