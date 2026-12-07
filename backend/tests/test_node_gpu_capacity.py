"""Tests for per-node GPU capacity helpers."""
from app.services.inference_service import (
    _gpu_requests_from_pod,
    _is_gpu_resource_key,
    _parse_int_resource,
)


def test_is_gpu_resource_key():
    assert _is_gpu_resource_key("nvidia.com/gpu")
    assert _is_gpu_resource_key("nvidia.com/mig-1g.5gb")
    assert _is_gpu_resource_key("amd.com/gpu")
    assert not _is_gpu_resource_key("cpu")
    assert not _is_gpu_resource_key("memory")


def test_gpu_requests_from_pod_sums_containers():
    pod = {
        "spec": {
            "containers": [
                {"resources": {"requests": {"nvidia.com/gpu": "2"}}},
                {"resources": {"requests": {"nvidia.com/gpu": "1"}}},
            ],
        },
        "status": {"phase": "Running"},
    }
    assert _gpu_requests_from_pod(pod) == {"nvidia.com/gpu": 3}


def test_gpu_requests_from_pod_ignores_terminal_phases():
    pod = {
        "spec": {
            "containers": [
                {"resources": {"requests": {"nvidia.com/gpu": "1"}}},
            ],
        },
        "status": {"phase": "Succeeded"},
    }
    assert _gpu_requests_from_pod(pod) == {}


def test_gpu_requests_from_pod_includes_init_containers():
    pod = {
        "spec": {
            "initContainers": [
                {"resources": {"requests": {"nvidia.com/gpu": "1"}}},
            ],
            "containers": [
                {"resources": {"requests": {"nvidia.com/gpu": "2"}}},
            ],
        },
        "status": {"phase": "Pending"},
    }
    assert _gpu_requests_from_pod(pod) == {"nvidia.com/gpu": 3}


def test_parse_int_resource():
    assert _parse_int_resource("4") == 4
    assert _parse_int_resource(2) == 2
    assert _parse_int_resource(None) == 0
    assert _parse_int_resource("0") == 0
