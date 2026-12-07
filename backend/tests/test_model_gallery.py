"""Tests for Model Gallery name validation and manifest generation."""
from __future__ import annotations

import pytest

from app.services.model_gallery_names import (
    gallery_model_host_path,
    validate_gallery_model_name,
)
from app.services.model_gallery_service import (
    enrich_gallery_entries,
    generate_gallery_vllm_deployment,
    gallery_deployments_using_model,
    resolve_gallery_vllm_source_image,
)


class TestValidateGalleryModelName:
    def test_valid_slug(self):
        directory, k8s, err = validate_gallery_model_name("bge-m3")
        assert err is None
        assert directory == "bge-m3"
        assert k8s == "bge-m3"

    def test_rejects_traversal(self):
        _, _, err = validate_gallery_model_name("../evil")
        assert err is not None

    def test_rejects_absolute_path(self):
        _, _, err = validate_gallery_model_name("/etc/passwd")
        assert err is not None

    def test_rejects_shell_metachar(self):
        _, _, err = validate_gallery_model_name("foo;rm")
        assert err is not None

    def test_rejects_reserved_imports_dir(self):
        _, _, err = validate_gallery_model_name(".imports")
        assert err is not None


class TestGalleryModelHostPath:
    def test_path_under_base(self):
        path = gallery_model_host_path("/srv/weaver/models", "bge-m3")
        assert path == "/srv/weaver/models/bge-m3"

    def test_rejects_invalid_name(self):
        with pytest.raises(ValueError):
            gallery_model_host_path("/srv/weaver/models", "../bad")


class TestGenerateGalleryVllmDeployment:
    def test_manifest_core_fields(self):
        manifest = generate_gallery_vllm_deployment(
            name="bge-m3",
            namespace="inference",
            directory_name="bge-m3",
            host_path="/srv/weaver/models/bge-m3",
            target_node="gpu-1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=1,
            cpu_request="2",
            cpu_limit="8",
            memory_request="8Gi",
            memory_limit="16Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args="--runner pooling --convert embed",
            use_shared_secret=True,
        )
        spec = manifest["spec"]["template"]["spec"]
        container = spec["containers"][0]
        assert spec["nodeName"] == "gpu-1"
        assert container["imagePullPolicy"] == "Never"
        assert container["args"][0] == "/models/bge-m3"
        assert manifest["spec"]["strategy"]["type"] == "Recreate"
        assert manifest["metadata"]["labels"]["weaverai.io/model-source"] == "gallery"
        volumes = spec["volumes"]
        model_vol = next(v for v in volumes if v["name"] == "model")
        assert model_vol["hostPath"]["path"] == "/srv/weaver/models/bge-m3"

    def test_pinned_manifest_has_seven_requirements(self):
        manifest = generate_gallery_vllm_deployment(
            name="bge-m3",
            namespace="inference",
            directory_name="bge-m3",
            host_path="/srv/weaver/models/bge-m3",
            target_node="gpu-1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=1,
            cpu_request="2",
            cpu_limit="8",
            memory_request="8Gi",
            memory_limit="16Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args="--max-model-len 512 --gpu-memory-utilization 0.15",
            gpu_pinning_enabled=True,
            gpu_device_index=1,
            gpu_device_uuid="GPU-yyyy",
            cdi_device="k8s.device-plugin.nvidia.com/gpu=GPU-yyyy",
            runtime_class_name="nvidia",
        )
        template = manifest["spec"]["template"]
        spec = template["spec"]
        container = spec["containers"][0]
        assert template["metadata"]["annotations"]["cdi.k8s.io/bge-m3"] == (
            "k8s.device-plugin.nvidia.com/gpu=GPU-yyyy"
        )
        assert spec["runtimeClassName"] == "nvidia"
        assert spec["nodeSelector"]["kubernetes.io/hostname"] == "gpu-1"
        env = {e["name"]: e["value"] for e in container["env"] if "value" in e}
        assert env["NVIDIA_VISIBLE_DEVICES"] == "all"
        assert env["CUDA_VISIBLE_DEVICES"] == "1"
        resources = container["resources"]
        for bucket in ("requests", "limits"):
            for key in resources.get(bucket, {}):
                assert not str(key).startswith("nvidia.com/")
        assert env["NVIDIA_VISIBLE_DEVICES"] != "GPU-yyyy"
        assert "cdi.k8s.io/bge-m3" not in manifest["metadata"].get("annotations", {})
        assert manifest["spec"]["strategy"]["type"] == "Recreate"

    def test_pinned_without_cdi_uses_cuda_visible_devices_only(self):
        manifest = generate_gallery_vllm_deployment(
            name="my-model",
            namespace="inference",
            directory_name="my-model",
            host_path="/srv/weaver/models/my-model",
            target_node="gpu-node-1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=1,
            cpu_request="2",
            cpu_limit="8",
            memory_request="8Gi",
            memory_limit="16Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args=None,
            gpu_pinning_enabled=True,
            gpu_device_index=0,
            gpu_device_uuid="GPU-0fe5",
            cdi_device=None,
            runtime_class_name="nvidia",
        )
        template = manifest["spec"]["template"]
        spec = template["spec"]
        container = spec["containers"][0]
        assert "annotations" not in template["metadata"]
        assert spec["runtimeClassName"] == "nvidia"
        env = {e["name"]: e["value"] for e in container["env"] if "value" in e}
        assert env["NVIDIA_VISIBLE_DEVICES"] == "all"
        assert env["CUDA_VISIBLE_DEVICES"] == "0"
        assert "nvidia.com/gpu" not in container["resources"].get("limits", {})

    def test_unpinned_still_requests_gpu_resource(self):
        manifest = generate_gallery_vllm_deployment(
            name="m1",
            namespace="inference",
            directory_name="m1",
            host_path="/srv/weaver/models/m1",
            target_node="n1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=1,
            cpu_request="2",
            cpu_limit="8",
            memory_request="8Gi",
            memory_limit="16Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args=None,
        )
        container = manifest["spec"]["template"]["spec"]["containers"][0]
        assert container["resources"]["limits"]["nvidia.com/gpu"] == "1"
        assert "annotations" not in manifest["spec"]["template"]["metadata"]

    def test_extra_args_appended(self):
        manifest = generate_gallery_vllm_deployment(
            name="m1",
            namespace="inference",
            directory_name="m1",
            host_path="/srv/weaver/models/m1",
            target_node="n1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=0,
            cpu_request="1",
            cpu_limit="2",
            memory_request="4Gi",
            memory_limit="8Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args="--max-model-len 4096",
        )
        container = manifest["spec"]["template"]["spec"]["containers"][0]
        args = container["args"]
        assert "--max-model-len" in args
        assert "4096" in args
        assert "--disable-custom-all-reduce" in args
        env_names = {e["name"] for e in container["env"]}
        assert "CUDA_VISIBLE_DEVICES" in env_names
        assert "VLLM_CPU_KVCACHE_SPACE" in env_names
        assert "VLLM_ENABLE_CUDA_COMPATIBILITY" not in env_names

    def test_cpu_only_strips_gpu_memory_utilization(self):
        manifest = generate_gallery_vllm_deployment(
            name="m1",
            namespace="inference",
            directory_name="m1",
            host_path="/srv/weaver/models/m1",
            target_node="n1",
            replicas=1,
            gpu_resource="nvidia.com/gpu",
            gpu_count=0,
            cpu_request="1",
            cpu_limit="2",
            memory_request="4Gi",
            memory_limit="8Gi",
            vllm_image="docker.io/vllm/vllm-openai:latest",
            extra_args="--max-model-len 512 --gpu-memory-utilization 0.40",
        )
        args = manifest["spec"]["template"]["spec"]["containers"][0]["args"]
        assert "--gpu-memory-utilization" not in args
        assert "0.40" not in args
        assert "--disable-custom-all-reduce" in args

    def test_resolve_gallery_vllm_source_image_cpu(self):
        assert "cpu" in resolve_gallery_vllm_source_image(0).lower() or "vllm-cpu" in resolve_gallery_vllm_source_image(0)

    def test_resolve_gallery_vllm_source_image_gpu(self):
        assert resolve_gallery_vllm_source_image(1) == resolve_gallery_vllm_source_image(2)


class TestGalleryDeploymentsUsingModel:
    def test_lists_matching_gallery_deployments(self, db):
        from app import models

        db.add(
            models.InferenceDeployment(
                name="bert-serving",
                model_name="bert-micro",
                model_source="gallery",
                target_node="gpu-1",
                status="running",
            )
        )
        db.add(
            models.InferenceDeployment(
                name="other-model",
                model_name="bert-tiny",
                model_source="gallery",
                target_node="gpu-1",
                status="running",
            )
        )
        db.commit()
        assert gallery_deployments_using_model(db, "bert-micro", "gpu-1") == [
            "bert-serving"
        ]
        assert gallery_deployments_using_model(db, "bert-micro", "gpu-2") == []

    def test_enrich_adds_fit_and_deployments(self, db):
        from app import models

        db.add(
            models.InferenceDeployment(
                name="bert-serving",
                model_name="bert-micro",
                model_source="gallery",
                target_node="gpu-1",
                namespace="inference",
                status="running",
            )
        )
        db.commit()
        rows = enrich_gallery_entries(
            db,
            "gpu-1",
            [{
                "directory_name": "bert-micro",
                "name": "bert-micro",
                "size_bytes": 2 * 1024 ** 3,
                "metadata": {"weight_bytes": 2 * 1024 ** 3},
            }],
            gpu_free_mib=20 * 1024,
            gpu_total_mib=24 * 1024,
        )
        assert rows[0]["deployments"] == ["bert-serving"]
        assert rows[0]["fit"]["status"] == "fits"

    def test_rejects_invalid_name_before_delete(self, db, monkeypatch):
        from app.services import model_gallery_service

        ok, msg, info = model_gallery_service.delete_gallery_model(
            db,
            "https://cluster",
            "token",
            "../evil",
            node="gpu-1",
        )
        assert not ok
        assert info is None
        assert "invalid" in msg.lower() or "must not" in msg.lower()


class TestGalleryScannerMetadata:
    def test_scanner_fills_metadata_from_config_without_sidecar(self, tmp_path):
        import json
        import os
        import subprocess
        import sys

        from app.services.model_gallery_service import _SCANNER_PYTHON

        model_dir = tmp_path / "my-model"
        model_dir.mkdir()
        (model_dir / "config.json").write_text(
            json.dumps(
                {
                    "model_type": "bert",
                    "architectures": ["BertModel"],
                    "hidden_size": 128,
                    "num_hidden_layers": 2,
                    "vocab_size": 1000,
                    "max_position_embeddings": 512,
                }
            ),
            encoding="utf-8",
        )
        (model_dir / "model.safetensors").write_bytes(b"0" * 64)

        env = os.environ.copy()
        env["GALLERY_BASE"] = str(tmp_path)
        proc = subprocess.run(
            [sys.executable, "-c", _SCANNER_PYTHON],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        models = payload["models"]
        assert len(models) == 1
        meta = models[0]["metadata"]
        assert meta["model_type"] == "bert"
        assert meta["max_position_embeddings"] == 512
        assert meta["estimated_params"] is not None
        assert models[0]["verification"]["status"] == "verified"


class TestEnvVarsGuardrails:
    def test_reserved_env_keys_rejected(self):
        with pytest.raises(ValueError, match="VLLM_API_KEY"):
            generate_gallery_vllm_deployment(
                name="m1",
                namespace="inference",
                directory_name="m1",
                host_path="/srv/weaver/models/m1",
                target_node="n1",
                replicas=1,
                gpu_resource="nvidia.com/gpu",
                gpu_count=1,
                cpu_request="2",
                cpu_limit="8",
                memory_request="8Gi",
                memory_limit="16Gi",
                vllm_image="vllm/vllm-openai:latest",
                extra_args=None,
                env_vars="VLLM_API_KEY=plaintext\nFOO=bar",
            )

    def test_hf_offline_override_rejected(self):
        with pytest.raises(ValueError, match="HF_HUB_OFFLINE"):
            generate_gallery_vllm_deployment(
                name="m1",
                namespace="inference",
                directory_name="m1",
                host_path="/srv/weaver/models/m1",
                target_node="n1",
                replicas=1,
                gpu_resource="nvidia.com/gpu",
                gpu_count=0,
                cpu_request="2",
                cpu_limit="8",
                memory_request="8Gi",
                memory_limit="16Gi",
                vllm_image="vllm/vllm-openai:latest",
                extra_args=None,
                env_vars="HF_HUB_OFFLINE=0",
            )


def test_get_pod_logs_rejects_flag_looking_pod_name(db, monkeypatch):
    """Viewer-supplied pod_name must not reach kubectl as a flag."""
    from types import SimpleNamespace

    from app.services import inference_service as svc

    monkeypatch.setattr(
        svc,
        "get_deployment",
        lambda _db, _name: SimpleNamespace(namespace="inference", name="m1"),
    )
    called = []

    def _fake_kubectl(cmd, *a, **k):
        called.append(cmd)
        return True, "ok"

    monkeypatch.setattr(svc, "_run_kubectl", _fake_kubectl)
    ok, msg = svc.get_pod_logs(
        db,
        "m1",
        "https://k8s",
        "token",
        pod_name="--server=http://evil:8080",
    )
    assert ok is False
    assert "Invalid pod_name" in msg
    assert called == []
