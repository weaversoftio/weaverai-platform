"""Tests for get_pod_logs_helper's previous-container-logs fallback on crash loops."""
import pytest
from kubernetes.client.rest import ApiException

from app.api import component_helpers
from app.api.component_helpers import HTTPException, get_pod_logs_helper


class _FakeWaiting:
    def __init__(self, reason):
        self.reason = reason
        self.message = None


class _FakeState:
    def __init__(self, waiting_reason):
        self.waiting = _FakeWaiting(waiting_reason) if waiting_reason else None
        self.terminated = None


class _FakeContainerStatus:
    def __init__(self, name, waiting_reason=None):
        self.name = name
        self.state = _FakeState(waiting_reason)


class _FakeContainer:
    def __init__(self, name):
        self.name = name


class _FakePodSpec:
    def __init__(self, container_names):
        self.containers = [_FakeContainer(n) for n in container_names]
        self.init_containers = []


class _FakePodStatus:
    def __init__(self, phase, container_statuses):
        self.phase = phase
        self.container_statuses = container_statuses
        self.init_container_statuses = []


class _FakePod:
    def __init__(self, phase, container_names, waiting_reason=None):
        self.spec = _FakePodSpec(container_names)
        self.status = _FakePodStatus(phase, [_FakeContainerStatus(container_names[0], waiting_reason)])


class _FakeCoreV1:
    """Stands in for kubernetes.client.CoreV1Api; log_responses is consumed in call order."""

    def __init__(self, pod, log_responses):
        self._pod = pod
        self._log_responses = list(log_responses)
        self.log_calls = []

    def read_namespaced_pod(self, name, namespace):
        return self._pod

    def read_namespaced_pod_log(self, name, namespace, container, tail_lines, timestamps, previous=False):
        self.log_calls.append(previous)
        result = self._log_responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def _patch(monkeypatch, fake):
    monkeypatch.setattr("kubernetes.client.CoreV1Api", lambda api_client: fake)
    monkeypatch.setattr(
        component_helpers, "get_current_cluster_info",
        lambda db: {"api_url": "https://k8s.example", "token": "tok"},
    )


def test_falls_back_to_previous_logs_on_crashloop(db, monkeypatch):
    pod = _FakePod("Running", ["app"], waiting_reason="CrashLoopBackOff")
    fake = _FakeCoreV1(pod, [
        ApiException(status=400, reason="container app is waiting to start: CrashLoopBackOff"),
        "previous logs\n",
    ])
    _patch(monkeypatch, fake)

    result = get_pod_logs_helper(name="c", pod_name="p", namespace="apps", tail_lines=100, db=db)

    assert result["previous"] is True
    assert result["logs"] == "previous logs\n"
    assert fake.log_calls == [False, True]


def test_raises_clear_error_when_no_previous_logs_either(db, monkeypatch):
    pod = _FakePod("Pending", ["app"], waiting_reason="CrashLoopBackOff")
    fake = _FakeCoreV1(pod, [
        ApiException(status=400, reason="container app is waiting to start: CrashLoopBackOff"),
        ApiException(status=400, reason="previous terminated container app not found"),
    ])
    _patch(monkeypatch, fake)

    with pytest.raises(HTTPException) as exc_info:
        get_pod_logs_helper(name="c", pod_name="p", namespace="apps", tail_lines=100, db=db)

    assert "CrashLoopBackOff" in exc_info.value.detail
    assert "Pending" in exc_info.value.detail


def test_normal_logs_unaffected(db, monkeypatch):
    pod = _FakePod("Running", ["app"])
    fake = _FakeCoreV1(pod, ["hello\n"])
    _patch(monkeypatch, fake)

    result = get_pod_logs_helper(name="c", pod_name="p", namespace="apps", tail_lines=100, db=db)

    assert result == {"logs": "hello\n", "pod": "p", "namespace": "apps", "container": "app", "previous": False}
    assert fake.log_calls == [False]
