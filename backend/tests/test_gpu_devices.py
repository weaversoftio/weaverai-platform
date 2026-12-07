"""Tests for GPU inventory parsing used by gallery pinning."""
from __future__ import annotations

import json

from app.services.gpu_device_service import _node_has_shared_gpu, _parse_inventory


def test_parse_inventory_uses_last_json_line():
    payload = {
        "devices": [
            {
                "index": 1,
                "uuid": "GPU-yyyy",
                "name": "H100",
                "memory_used_mib": 1024,
                "memory_total_mib": 81559,
                "memory_free_mib": 80535,
                "cdi_device": "k8s.device-plugin.nvidia.com/gpu=GPU-yyyy",
                "processes": [],
            }
        ],
        "error": None,
    }
    raw = "starting nvidia-smi\n" + json.dumps(payload)
    parsed = _parse_inventory(raw)
    assert parsed["devices"][0]["uuid"] == "GPU-yyyy"
    assert parsed["devices"][0]["cdi_device"].startswith("k8s.device-plugin.nvidia.com/gpu=")


def test_parse_inventory_empty():
    parsed = _parse_inventory("")
    assert parsed["devices"] == []
    assert "empty" in parsed["error"]


def test_parse_inventory_invalid_json():
    parsed = _parse_inventory("not-json")
    assert parsed["devices"] == []
    assert "invalid" in parsed["error"]


def test_node_has_shared_gpu(monkeypatch):
    from app.services import gpu_device_service as gds

    def _ok(_args, _url, _token):
        return True, json.dumps({
            "status": {"allocatable": {"nvidia.com/gpu.shared": "8", "cpu": "32"}},
        })

    monkeypatch.setattr(gds, "_run_kubectl", _ok)
    assert _node_has_shared_gpu("https://k8s", "token", "gpu-1") is True


def test_node_without_shared_gpu(monkeypatch):
    from app.services import gpu_device_service as gds

    def _ok(_args, _url, _token):
        return True, json.dumps({
            "status": {"allocatable": {"nvidia.com/gpu": "2", "cpu": "32"}},
        })

    monkeypatch.setattr(gds, "_run_kubectl", _ok)
    assert _node_has_shared_gpu("https://k8s", "token", "gpu-1") is False


def test_node_time_slicing_rename_by_default_false():
    from app.services.gpu_device_service import node_dict_has_shared_gpu

    assert node_dict_has_shared_gpu({
        "metadata": {"labels": {"nvidia.com/gpu.count": "2"}},
        "status": {"allocatable": {"nvidia.com/gpu": "16", "cpu": "32"}},
    }) is True


def test_node_physical_gpu_count_matches_allocatable_not_shared():
    from app.services.gpu_device_service import node_dict_has_shared_gpu

    assert node_dict_has_shared_gpu({
        "metadata": {"labels": {"nvidia.com/gpu.count": "2"}},
        "status": {"allocatable": {"nvidia.com/gpu": "2", "cpu": "32"}},
    }) is False


def test_node_mig_allocatable_not_treated_as_time_slicing():
    from app.services.gpu_device_service import node_dict_has_shared_gpu

    assert node_dict_has_shared_gpu({
        "metadata": {"labels": {"nvidia.com/gpu.count": "2"}},
        "status": {
            "allocatable": {
                "nvidia.com/gpu": "0",
                "nvidia.com/mig-1g.10gb": "14",
            },
        },
    }) is False
