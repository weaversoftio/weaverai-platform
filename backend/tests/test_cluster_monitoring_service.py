"""Unit tests for cluster_monitoring_service.

Kubernetes API calls are exercised by monkeypatching `kubernetes.client`'s
class constructors used inside the service module (the service builds a
fresh ApiClient/CustomObjectsApi per call, same as gpu_operator_service);
Prometheus HTTP calls are exercised by monkeypatching `httpx.get`. A real
`models.Cluster(is_connected=True)` row is inserted so `get_current_cluster_info`
(from `cluster_service`, itself untouched/un-mocked) resolves normally.
"""
from types import SimpleNamespace

import pytest
from kubernetes.client.rest import ApiException

from app import models
from app.services import cluster_monitoring_service as cms


def _connect_cluster(db):
    db.add(models.Cluster(name="c1", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.commit()


def _install_prometheus(db, namespace="monitoring"):
    db.add(models.InfrastructureComponent(
        name=cms.PROMETHEUS_COMPONENT_NAME, version="1.0", status="installed", namespace=namespace,
    ))
    db.commit()


class _FakeHTTPResponse:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or str(payload)

    def json(self):
        return self._payload


# --- is_metrics_server_installed --------------------------------------------

def test_is_metrics_server_installed_false_when_no_cluster(db):
    assert cms.is_metrics_server_installed(db) is False


def test_is_metrics_server_installed_true(db, monkeypatch):
    _connect_cluster(db)

    class _FakeCustomObjectsApi:
        def __init__(self, api_client):
            pass

        def list_cluster_custom_object(self, group, version, plural):
            return {"items": [{"metadata": {"name": "node-1"}}]}

    monkeypatch.setattr(cms.client, "CustomObjectsApi", _FakeCustomObjectsApi)
    assert cms.is_metrics_server_installed(db) is True


def test_is_metrics_server_installed_false_on_api_exception(db, monkeypatch):
    _connect_cluster(db)

    class _FakeCustomObjectsApi:
        def __init__(self, api_client):
            pass

        def list_cluster_custom_object(self, group, version, plural):
            raise ApiException(status=404, reason="not found")

    monkeypatch.setattr(cms.client, "CustomObjectsApi", _FakeCustomObjectsApi)
    assert cms.is_metrics_server_installed(db) is False


# --- is_prometheus_installed / resolve_prometheus_base_url -------------------

def test_is_prometheus_installed_false_by_default(db):
    assert cms.is_prometheus_installed(db) is False


def test_is_prometheus_installed_true_when_installed(db):
    _install_prometheus(db)
    assert cms.is_prometheus_installed(db) is True


def test_resolve_prometheus_base_url_raises_clear_error_when_not_installed(db):
    with pytest.raises(cms.PrometheusNotInstalled) as excinfo:
        cms.resolve_prometheus_base_url(db)
    assert "not installed" in str(excinfo.value)
    assert "UI & Monitor" in str(excinfo.value)


def test_resolve_prometheus_base_url_derives_from_component_namespace(db):
    _install_prometheus(db, namespace="monitoring")
    url = cms.resolve_prometheus_base_url(db)
    assert url == f"http://{cms.PROMETHEUS_SERVICE_NAME}.monitoring.svc.cluster.local:{cms.PROMETHEUS_PORT}"


def test_resolve_prometheus_base_url_falls_back_to_default_namespace(db):
    db.add(models.InfrastructureComponent(
        name=cms.PROMETHEUS_COMPONENT_NAME, version="1.0", status="installed", namespace=None,
    ))
    db.commit()
    url = cms.resolve_prometheus_base_url(db)
    assert f".{cms.PROMETHEUS_DEFAULT_NAMESPACE}.svc.cluster.local:" in url


# --- get_node_usage / get_pod_usage: not-installed fails clearly -------------

def test_get_node_usage_not_installed_raises_clear_error(db):
    with pytest.raises(cms.PrometheusNotInstalled) as excinfo:
        cms.get_node_usage(db)
    assert "kube-prometheus-stack is not installed" in str(excinfo.value)


def test_get_pod_usage_not_installed_raises_clear_error(db):
    with pytest.raises(cms.PrometheusNotInstalled):
        cms.get_pod_usage(db)


# --- get_node_usage: successful-path parse of a mocked Prometheus response ---

def _vector(instance, value):
    return [{"metric": {"instance": instance}, "value": [1700000000, str(value)]}]


def test_get_node_usage_parses_mocked_prometheus_response(db, monkeypatch):
    _install_prometheus(db)

    def fake_get(url, params=None, timeout=None):
        query = (params or {}).get("query", "")
        if "node_cpu_seconds_total" in query:
            result = _vector("node-1:9100", "0.25")
        elif "node_memory_MemAvailable_bytes" in query:
            result = _vector("node-1:9100", str(2 * 1024**3))
        elif "node_memory_MemTotal_bytes" in query:
            result = _vector("node-1:9100", str(8 * 1024**3))
        elif "node_filesystem_avail_bytes" in query:
            result = _vector("node-1:9100", str(50 * 1024**3))
        elif "node_filesystem_size_bytes" in query:
            result = _vector("node-1:9100", str(100 * 1024**3))
        elif "node_network_receive_bytes_total" in query:
            result = _vector("node-1:9100", "1000")
        elif "node_network_transmit_bytes_total" in query:
            result = _vector("node-1:9100", "500")
        else:
            result = []
        return _FakeHTTPResponse(200, {"status": "success", "data": {"result": result}})

    monkeypatch.setattr(cms.httpx, "get", fake_get)

    result = cms.get_node_usage(db)
    assert result["available"] is True
    assert len(result["nodes"]) == 1
    node = result["nodes"][0]
    assert node["instance"] == "node-1:9100"
    assert node["cpu_usage_ratio"] == pytest.approx(0.25)
    assert node["memory_total_bytes"] == pytest.approx(8 * 1024**3)
    assert node["memory_used_bytes"] == pytest.approx(6 * 1024**3)
    assert node["memory_used_ratio"] == pytest.approx(0.75)
    assert node["disk_used_ratio"] == pytest.approx(0.5)
    assert node["network_receive_bytes_per_second"] == pytest.approx(1000.0)
    assert node["network_transmit_bytes_per_second"] == pytest.approx(500.0)


def test_get_pod_usage_parses_mocked_prometheus_response(db, monkeypatch):
    _install_prometheus(db)

    def fake_get(url, params=None, timeout=None):
        query = (params or {}).get("query", "")
        if "container_cpu_usage_seconds_total" in query:
            result = [{"metric": {"namespace": "platform", "pod": "api-0"}, "value": [1700000000, "0.1"]}]
        elif "container_memory_working_set_bytes" in query:
            result = [{"metric": {"namespace": "platform", "pod": "api-0"}, "value": [1700000000, "104857600"]}]
        else:
            result = []
        return _FakeHTTPResponse(200, {"status": "success", "data": {"result": result}})

    monkeypatch.setattr(cms.httpx, "get", fake_get)

    result = cms.get_pod_usage(db, namespace="platform")
    assert result["available"] is True
    assert result["namespace_filter"] == "platform"
    assert result["pods"] == [
        {
            "namespace": "platform",
            "pod": "api-0",
            "cpu_usage_cores": pytest.approx(0.1),
            "memory_working_set_bytes": pytest.approx(104857600.0),
        }
    ]


def test_get_node_usage_raises_query_error_on_non_2xx(db, monkeypatch):
    _install_prometheus(db)

    def fake_get(url, params=None, timeout=None):
        return _FakeHTTPResponse(500, text="internal error")

    monkeypatch.setattr(cms.httpx, "get", fake_get)

    with pytest.raises(cms.PrometheusQueryError):
        cms.get_node_usage(db)


def test_prom_query_raises_on_connection_error(monkeypatch):
    import httpx as real_httpx

    def fake_get(url, params=None, timeout=None):
        raise real_httpx.ConnectError("boom")

    monkeypatch.setattr(cms.httpx, "get", fake_get)

    with pytest.raises(cms.PrometheusQueryError):
        cms._prom_query("http://prometheus.monitoring.svc.cluster.local:9090", "up")


# --- get_pod_series ----------------------------------------------------------

def test_get_pod_series_unavailable_when_prometheus_not_installed(db):
    assert cms.get_pod_series(db, "default", ["a"], 30, "30s") == {"available": False, "pods": []}


def test_get_pod_series_parses_series_and_requests(db, monkeypatch):
    _install_prometheus(db)
    queries = []

    def fake_range(base_url, promql, start, end, step):
        queries.append(promql)
        assert 'container!=""' in promql and 'container!="POD"' in promql
        assert step == "30s"
        if "cpu" in promql:
            return [{"metric": {"pod": "web-1"}, "values": [[1, "0.5"], [2, "0.25"]]}]
        return [{"metric": {"pod": "web-1"}, "values": [[1, "100"], [2, "bad"]]}]

    def fake_query(base_url, promql):
        if "requests" in promql and 'resource="cpu"' in promql:
            return [{"metric": {"pod": "web-1"}, "value": [0, "0.1"]}]
        if "limits" in promql and 'resource="memory"' in promql:
            return [{"metric": {"pod": "web-1"}, "value": [0, "1024"]}]
        return []

    monkeypatch.setattr(cms, "_prom_query_range", fake_range)
    monkeypatch.setattr(cms, "_prom_query", fake_query)
    out = cms.get_pod_series(db, "default", ["web-1", "web-2"], 30, "30s")
    assert out["available"] is True
    web1, web2 = out["pods"]
    assert web1 == {
        "pod": "web-1",
        "cpu": [[1.0, 0.5], [2.0, 0.25]],
        "mem": [[1.0, 100.0]],
        "cpu_request": 0.1,
        "cpu_limit": None,
        "mem_request": None,
        "mem_limit": 1024.0,
    }
    assert web2["cpu"] == [] and web2["cpu_request"] is None
    assert len(queries) == 2


def test_get_pod_series_requests_null_when_ksm_missing(db, monkeypatch):
    _install_prometheus(db)
    monkeypatch.setattr(cms, "_prom_query_range", lambda *a, **k: [])

    def boom(base_url, promql):
        raise cms.PrometheusQueryError("nope")

    monkeypatch.setattr(cms, "_prom_query", boom)
    out = cms.get_pod_series(db, "default", ["a"], 30, "30s")
    assert out["pods"][0]["cpu_request"] is None


@pytest.mark.parametrize("ns", ['x"}', "UPPER", "a b", "-a", "a" * 64, ""])
def test_validate_namespace_rejects(ns):
    with pytest.raises(ValueError):
        cms.validate_namespace(ns)


@pytest.mark.parametrize("pod", ['a"}|x{', "a|b", "Pod", "a_b", ".a", "a" * 254, "a\\b"])
def test_validate_pod_name_rejects(pod):
    with pytest.raises(ValueError):
        cms.validate_pod_name(pod)


def test_validate_accepts_valid_names():
    assert cms.validate_namespace("kube-system") == "kube-system"
    assert cms.validate_pod_name("web-7d9f.abc-1") == "web-7d9f.abc-1"


def test_pod_label_matcher_rejects_injection():
    with pytest.raises(ValueError):
        cms._pod_label_matcher('x"} or vector(1) #')


def test_series_route_400_on_bad_pod_and_unavailable_200(client):
    r = client.get("/api/cluster-monitoring/pods/default/series", params={"pods": 'a",b"}'})
    assert r.status_code == 400
    r = client.get("/api/cluster-monitoring/pods/BAD_NS/series", params={"pods": "a"})
    assert r.status_code == 400
    r = client.get("/api/cluster-monitoring/pods/default/series", params={"pods": "a,b"})
    assert r.status_code == 200
    assert r.json() == {"available": False, "pods": []}


def test_series_route_clamps_minutes_and_derives_step(client, monkeypatch):
    seen = {}

    def fake(db, namespace, pods, minutes, step):
        seen.update(minutes=minutes, step=step, pods=pods)
        return {"available": True, "pods": []}

    monkeypatch.setattr(cms, "get_pod_series", fake)
    client.get("/api/cluster-monitoring/pods/default/series", params={"pods": "a, b", "minutes": 1})
    assert seen == {"minutes": 5, "step": "5s", "pods": ["a", "b"]}
    client.get("/api/cluster-monitoring/pods/default/series", params={"pods": "a", "minutes": 999})
    assert seen["minutes"] == 180 and seen["step"] == "180s"
