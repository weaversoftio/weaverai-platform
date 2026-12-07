"""Guardrail tests for InferenceDeployRequest: bounds + k8s quantity format
+ request<=limit, so bad model-deploy configs 422 before anything is deployed."""
import pytest
from pydantic import ValidationError

from app.schemas import InferenceDeployRequest


def _request(**overrides):
    base = {"name": "my-model", "model_name": "some/model"}
    base.update(overrides)
    return InferenceDeployRequest(**base)


def test_default_request_is_valid():
    req = _request()
    assert req.replicas == 1
    assert req.cpu_request == "2"
    assert req.create_external_access is False


def test_gallery_external_access_fields():
    req = _request(
        model_source="gallery",
        gallery_model_name="bge-m3",
        target_node="gpu-1",
        create_external_access=True,
        external_hostname="bge-m3.example.com",
    )
    assert req.create_external_access is True
    assert req.external_hostname == "bge-m3.example.com"


def test_negative_replicas_rejected():
    with pytest.raises(ValidationError):
        _request(replicas=-1)


def test_replicas_far_above_cap_rejected():
    with pytest.raises(ValidationError):
        _request(replicas=100000)


def test_gpu_count_negative_rejected():
    with pytest.raises(ValidationError):
        _request(gpu_count=-1)


@pytest.mark.parametrize("value", ["2", "0.5", "500m"])
def test_valid_cpu_quantity_formats_accepted(value):
    assert _request(cpu_request=value).cpu_request == value


@pytest.mark.parametrize("value", ["two", "5xi", "-1", ""])
def test_invalid_cpu_quantity_format_rejected(value):
    with pytest.raises(ValidationError):
        _request(cpu_request=value)


@pytest.mark.parametrize("value", ["6Gi", "512Mi", "1Ti"])
def test_valid_memory_quantity_formats_accepted(value):
    assert _request(memory_limit=value).memory_limit == value


def test_invalid_memory_quantity_format_rejected():
    with pytest.raises(ValidationError):
        _request(memory_limit="6gigs")


def test_cpu_request_exceeds_limit_rejected():
    with pytest.raises(ValidationError):
        _request(cpu_request="10", cpu_limit="2")


def test_cpu_request_within_limit_accepted():
    req = _request(cpu_request="1", cpu_limit="4")
    assert req.cpu_request == "1" and req.cpu_limit == "4"


def test_memory_request_exceeds_limit_rejected():
    with pytest.raises(ValidationError):
        _request(memory_request="20Gi", memory_limit="6Gi")


def test_container_port_out_of_range_rejected():
    with pytest.raises(ValidationError):
        _request(container_port=70000)
