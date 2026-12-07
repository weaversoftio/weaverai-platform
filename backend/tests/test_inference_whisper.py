"""Tests for the "whisper" (speaches) inference runtime."""
import pytest

from app import models, schemas
from app.services import inference_service, litellm_client


def _base_request(**overrides):
    defaults = dict(
        name="my-whisper",
        model_name="Systran/faster-whisper-small",
        model_source="remote",
        namespace="inference",
        inference_runtime="whisper",
        gpu_count=1,
    )
    defaults.update(overrides)
    return schemas.InferenceDeployRequest(**defaults)


# ---------------------------------------------------------------------------
# Manifest generation (pure functions, no kubectl/DB involved)
# ---------------------------------------------------------------------------

def test_generate_whisper_manifest_gpu_sets_cuda_device_and_gpu_resources():
    manifest = inference_service._generate_whisper_deployment_manifest(
        name="my-whisper",
        namespace="inference",
        model_name="Systran/faster-whisper-small",
        replicas=1,
        gpu_resource="nvidia.com/gpu",
        gpu_count=1,
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        image="ghcr.io/speaches-ai/speaches:latest-cuda",
        target_node=None,
        request_auth_token=None,
        container_port=8000,
        health_path="/health",
        liveness_initial_delay_seconds=60,
        liveness_period_seconds=30,
        liveness_failure_threshold=3,
        readiness_initial_delay_seconds=10,
        readiness_period_seconds=10,
        readiness_failure_threshold=3,
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]

    assert container["name"] == "whisper"
    assert "command" not in container
    assert "args" not in container

    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["WHISPER__INFERENCE_DEVICE"] == "cuda"
    assert env["PRELOAD_MODELS"] == '["Systran/faster-whisper-small"]'
    assert env["UVICORN_PORT"] == "8000"

    assert container["resources"]["requests"]["nvidia.com/gpu"] == "1"
    assert container["resources"]["limits"]["nvidia.com/gpu"] == "1"

    volumes = manifest["spec"]["template"]["spec"]["volumes"]
    assert volumes == [
        {
            "name": "hf-cache",
            "persistentVolumeClaim": {"claimName": "my-whisper-model-cache"},
        }
    ]
    assert container["volumeMounts"] == [
        {"name": "hf-cache", "mountPath": "/home/ubuntu/.cache/huggingface/hub"}
    ]


def test_generate_whisper_manifest_cpu_omits_gpu_resource():
    manifest = inference_service._generate_whisper_deployment_manifest(
        name="my-whisper",
        namespace="inference",
        model_name="Systran/faster-whisper-small",
        replicas=1,
        gpu_resource="nvidia.com/gpu",
        gpu_count=0,
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        image="ghcr.io/speaches-ai/speaches:latest-cpu",
        target_node=None,
        request_auth_token=None,
        container_port=8000,
        health_path="/health",
        liveness_initial_delay_seconds=60,
        liveness_period_seconds=30,
        liveness_failure_threshold=3,
        readiness_initial_delay_seconds=10,
        readiness_period_seconds=10,
        readiness_failure_threshold=3,
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["WHISPER__INFERENCE_DEVICE"] == "cpu"
    assert "nvidia.com/gpu" not in container["resources"]["requests"]
    assert "nvidia.com/gpu" not in container["resources"]["limits"]


def test_generate_whisper_manifest_injects_api_key_from_secret_when_token_set():
    manifest = inference_service._generate_whisper_deployment_manifest(
        name="my-whisper",
        namespace="inference",
        model_name="Systran/faster-whisper-small",
        replicas=1,
        gpu_resource="nvidia.com/gpu",
        gpu_count=0,
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        image="ghcr.io/speaches-ai/speaches:latest-cpu",
        target_node=None,
        request_auth_token="secret-token",
        container_port=8000,
        health_path="/health",
        liveness_initial_delay_seconds=60,
        liveness_period_seconds=30,
        liveness_failure_threshold=3,
        readiness_initial_delay_seconds=10,
        readiness_period_seconds=10,
        readiness_failure_threshold=3,
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]
    api_key_env = next(e for e in container["env"] if e["name"] == "API_KEY")
    assert api_key_env["valueFrom"]["secretKeyRef"] == {
        "name": "my-whisper-request-auth-token",
        "key": "token",
    }


def test_generate_whisper_manifest_local_source_mounts_hostpath_and_sets_offline_env():
    manifest = inference_service._generate_whisper_deployment_manifest(
        name="my-whisper",
        namespace="inference",
        model_name="Systran/faster-whisper-small",
        replicas=1,
        gpu_resource="nvidia.com/gpu",
        gpu_count=0,
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        image="ghcr.io/speaches-ai/speaches:latest-cpu",
        target_node="node1",
        request_auth_token=None,
        container_port=8000,
        health_path="/health",
        liveness_initial_delay_seconds=60,
        liveness_period_seconds=30,
        liveness_failure_threshold=3,
        readiness_initial_delay_seconds=10,
        readiness_period_seconds=10,
        readiness_failure_threshold=3,
        model_source="local",
        local_model_path="/home/weaver/whisper-models",
    )
    pod_spec = manifest["spec"]["template"]["spec"]
    container = pod_spec["containers"][0]

    assert pod_spec["nodeName"] == "node1"
    assert pod_spec["volumes"] == [
        {
            "name": "hf-cache-hostpath",
            "hostPath": {"path": "/home/weaver/whisper-models", "type": "Directory"},
        }
    ]
    # Writable: HF_HUB_OFFLINE skips the .locks dir on the happy path, but an
    # incidental makedirs/.no_exist write against a read-only mount kills the pod.
    assert container["volumeMounts"] == [
        {
            "name": "hf-cache-hostpath",
            "mountPath": "/home/ubuntu/.cache/huggingface/hub",
            "readOnly": False,
        }
    ]
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["PRELOAD_MODELS"] == '["Systran/faster-whisper-small"]'
    # huggingface_hub derives its cache root from $HOME at import time; if HOME is not
    # pinned the mount above can be silently bypassed.
    assert env["HOME"] == "/home/ubuntu"


def test_generate_deployment_manifest_dispatches_whisper():
    manifest = inference_service._generate_deployment_manifest(
        name="my-whisper",
        namespace="inference",
        model_name="Systran/faster-whisper-small",
        replicas=1,
        gpu_resource="nvidia.com/gpu",
        gpu_count=1,
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        vllm_image="ghcr.io/speaches-ai/speaches:latest-cuda",
        model_source="remote",
        target_node=None,
        local_model_path=None,
        request_auth_token=None,
        context_window=8192,
        extra_args=None,
        container_port=8000,
        health_path="/health",
        inference_runtime="whisper",
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]
    assert container["name"] == "whisper"


# ---------------------------------------------------------------------------
# deploy_model() validation branches (return before any kubectl call)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "malicious_model_name",
    [
        'a/b"; rm -rf / #',
        "a/b`id`",
        "a/b$(id)",
        "a/b && id",
        "../../etc/passwd",
    ],
)
def test_deploy_model_rejects_shell_metacharacters_in_whisper_local_model_name(
    db, monkeypatch, malicious_model_name
):
    # Guards the preflight's expected_subpath construction, which is derived from
    # model_name: reject anything that isn't a plain HF repo id before it can reach
    # a shell command, rather than relying solely on the checker pod's arg-passing.
    monkeypatch.setattr(
        inference_service,
        "_run_kubectl",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must be rejected before any kubectl call")
        ),
    )
    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(
            model_source="local",
            local_model_path="/mnt/x",
            target_node="node1",
            model_name=malicious_model_name,
        ),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is False
    assert "plain Hugging Face repo id" in msg
    assert deployment is None


def test_deploy_model_rejects_whisper_local_without_model_name(db):
    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(
            model_source="local",
            local_model_path="/mnt/x",
            target_node="node1",
            model_name="",
        ),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is False
    assert "requires model_name" in msg
    assert deployment is None


def test_deploy_model_whisper_local_runs_hostpath_preflight_and_skips_pvc(db, monkeypatch):
    monkeypatch.setattr(inference_service, "_run_kubectl", lambda *a, **k: (True, "ok"))

    captured = {}

    def _fake_validate(**kwargs):
        captured.update(kwargs)
        return True, "ok"

    monkeypatch.setattr(inference_service, "_validate_local_model_host_path", _fake_validate)

    def _fail_if_called(*a, **k):
        raise AssertionError("PVC/HF-remote flow must be skipped for whisper local source")

    monkeypatch.setattr(inference_service, "_wait_for_pvc_bound", _fail_if_called)
    monkeypatch.setattr(inference_service, "resolve_hf_remote_storage", _fail_if_called)
    monkeypatch.setattr(inference_service, "wait_for_hf_pvc_bound", _fail_if_called)
    monkeypatch.setattr(inference_service, "ensure_inference_namespace", _fail_if_called)

    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(
            model_source="local",
            local_model_path="/home/weaver/whisper-models",
            target_node="node1",
        ),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is True, msg
    assert deployment is not None
    assert deployment.model_source == "local"
    assert captured["host_path"] == "/home/weaver/whisper-models"
    assert captured["target_node"] == "node1"
    assert captured["expected_subpath"] == "models--Systran--faster-whisper-small"


def test_deploy_model_whisper_local_preflight_failure_blocks_deploy(db, monkeypatch):
    monkeypatch.setattr(inference_service, "_run_kubectl", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(
        inference_service,
        "_validate_local_model_host_path",
        lambda **k: (False, "Model path does not contain expected cache dir"),
    )

    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(
            model_source="local",
            local_model_path="/home/weaver/whisper-models",
            target_node="node1",
        ),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is False
    assert "expected cache dir" in msg
    # Deployment record exists (created before the preflight) but marked failed.
    assert deployment is not None
    assert deployment.status == "failed"


def test_deploy_model_still_rejects_unknown_runtime(db):
    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(inference_runtime="not-a-real-runtime"),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is False
    assert "Unsupported inference_runtime" in msg
    assert deployment is None


@pytest.mark.parametrize(
    "gpu_count,expected_image",
    [
        (0, "ghcr.io/speaches-ai/speaches:latest-cpu"),
        (1, "ghcr.io/speaches-ai/speaches:latest-cuda"),
    ],
)
def test_deploy_model_whisper_default_image_by_gpu_count(db, monkeypatch, gpu_count, expected_image):
    monkeypatch.setattr(inference_service, "_run_kubectl", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(
        inference_service,
        "_wait_for_pvc_bound",
        lambda **k: (True, "bound"),
    )

    def _fail_if_called(*a, **k):
        raise AssertionError("HF-repo PVC flow must be skipped for whisper")

    monkeypatch.setattr(inference_service, "resolve_hf_remote_storage", _fail_if_called)
    monkeypatch.setattr(inference_service, "wait_for_hf_pvc_bound", _fail_if_called)
    monkeypatch.setattr(inference_service, "ensure_inference_namespace", _fail_if_called)

    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(name=f"whisper-gpu-{gpu_count}", gpu_count=gpu_count, vllm_image=""),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is True, msg
    assert deployment is not None
    assert deployment.vllm_image == expected_image
    assert deployment.inference_runtime == "whisper"


# ---------------------------------------------------------------------------
# Local-path preflight
# ---------------------------------------------------------------------------

def test_preflight_uses_configured_image(monkeypatch):
    # Air-gapped nodes cannot pull the bare Docker Hub default, so the checker image
    # has to be overridable — the operator cannot reach it from the deploy form.
    monkeypatch.setattr(
        inference_service.settings, "inference_preflight_image", "reg.local/busybox:1.36"
    )
    applied = {}

    def _fake_kubectl(args, *a, **k):
        if args[0] == "apply":
            applied["manifest"] = k.get("stdin_data", "")
            return False, "boom"  # short-circuit; we only care about the manifest
        return True, ""

    monkeypatch.setattr(inference_service, "_run_kubectl", _fake_kubectl)

    inference_service._validate_local_model_host_path(
        name="m", namespace="inference", target_node="node1",
        host_path="/mnt/x", cluster_api_url="https://fake", cluster_token="fake",
    )
    assert "reg.local/busybox:1.36" in applied["manifest"]


def test_preflight_reports_image_pull_failure_not_a_missing_path(monkeypatch):
    # Regression: an unpullable checker image used to be reported as "model path does
    # not contain expected cache dir", sending operators to debug a correct directory.
    def _fake_kubectl(args, *a, **k):
        if args[0] == "apply":
            return True, "created"
        if args[0] == "wait":
            return False, "timed out"
        if args[0] == "get" and "jsonpath={.status.phase}" in args:
            return True, "Pending"
        if args[0] == "get":
            return True, "ImagePullBackOff"
        return True, ""

    monkeypatch.setattr(inference_service, "_run_kubectl", _fake_kubectl)

    ok, msg = inference_service._validate_local_model_host_path(
        name="m", namespace="inference", target_node="node1",
        host_path="/mnt/x", cluster_api_url="https://fake", cluster_token="fake",
        expected_subpath="models--Systran--faster-whisper-small",
    )
    assert ok is False
    assert "could not be pulled" in msg
    assert "INFERENCE_PREFLIGHT_IMAGE" in msg
    assert "does not contain expected cache dir" not in msg


# ---------------------------------------------------------------------------
# LiteLLM gateway registration
# ---------------------------------------------------------------------------

def test_add_model_to_gateway_whisper_sets_audio_transcription_mode(db, monkeypatch):
    deployment = models.InferenceDeployment(
        name="my-whisper",
        model_name="Systran/faster-whisper-small",
        model_source="remote",
        namespace="inference",
        inference_runtime="whisper",
        vllm_image="ghcr.io/speaches-ai/speaches:latest-cpu",
        container_port=8000,
        service_port=8000,
    )
    db.add(deployment)
    db.add(models.InfrastructureComponent(
        name="litellm", version="1.0.0", status="installed", namespace="inference",
    ))
    db.commit()

    monkeypatch.setattr(
        litellm_client.component_service,
        "get_gateway_component_variables",
        lambda name: {
            "values_yaml": "envVars:\n  PROXY_MASTER_KEY: test-master-key\n",
            "pipeline_vars": {},
        },
    )

    captured = {}

    class _FakeResponse:
        status_code = 200
        text = "{}"

        def json(self):
            return {"model_id": "abc123"}

    def _fake_post(url, json, headers, timeout):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeResponse()

    monkeypatch.setattr(inference_service.requests, "post", _fake_post)

    ok, msg, resp = inference_service.add_model_to_gateway(db, "my-whisper")

    assert ok is True, msg
    assert captured["json"]["model_info"] == {"mode": "audio_transcription"}
    assert captured["json"]["litellm_params"]["custom_llm_provider"] == "openai"
    assert captured["json"]["litellm_params"]["model"] == "Systran/faster-whisper-small"
    # LiteLLM hands api_base to the OpenAI SDK, which appends /audio/transcriptions;
    # speaches serves that under /v1. Without the suffix every call 404s.
    assert captured["json"]["litellm_params"]["api_base"].endswith("/v1")


def test_deploy_model_local_source_still_registers_in_gateway(db, monkeypatch):
    # Regression: local source was excluded from gateway registration, which stranded
    # exactly the air-gapped installs that can only use a local path — and logged nothing.
    monkeypatch.setattr(inference_service, "_run_kubectl", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(
        inference_service, "_validate_local_model_host_path", lambda **k: (True, "ok")
    )
    monkeypatch.setattr(litellm_client, "_is_litellm_installed", lambda db: True)

    called = {}

    def _fake_add(db_, name):
        called["name"] = name
        return True, "added", {"model_id": "x"}

    monkeypatch.setattr(inference_service, "add_model_to_gateway", _fake_add)

    ok, msg, deployment = inference_service.deploy_model(
        db,
        _base_request(
            name="whisper-local-gw",
            model_source="local",
            local_model_path="/home/weaver/whisper-models",
            target_node="node1",
            add_to_gateway=True,
        ),
        cluster_api_url="https://fake",
        cluster_token="fake",
    )
    assert ok is True, msg
    assert called.get("name") == "whisper-local-gw"
    assert deployment is not None
    assert "[add to gateway]" in (deployment.deployment_logs or "")


def test_remove_model_from_gateway_deletes_by_model_info_id(db, monkeypatch):
    db.add(models.InfrastructureComponent(
        name="litellm", version="1.0.0", status="installed", namespace="inference",
    ))
    db.commit()

    monkeypatch.setattr(
        litellm_client.component_service,
        "get_gateway_component_variables",
        lambda name: {
            "values_yaml": "envVars:\n  PROXY_MASTER_KEY: test-master-key\n",
            "pipeline_vars": {},
        },
    )

    deleted_ids = []

    class _InfoResp:
        status_code = 200
        text = "{}"

        def json(self):
            return {
                "data": [
                    {
                        "model_name": "qwen3",
                        "model_info": {"id": "id-qwen3"},
                    },
                    {
                        "model_name": "other",
                        "model_info": {"id": "id-other"},
                    },
                ]
            }

    class _DeleteResp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"message": "ok"}

    def _fake_get(url, headers, timeout):
        assert url.endswith("/model/info")
        return _InfoResp()

    def _fake_post(url, json, headers, timeout):
        assert url.endswith("/model/delete")
        deleted_ids.append(json["id"])
        return _DeleteResp()

    monkeypatch.setattr(inference_service.requests, "get", _fake_get)
    monkeypatch.setattr(inference_service.requests, "post", _fake_post)

    ok, msg = inference_service.remove_model_from_gateway(db, "qwen3")
    assert ok is True, msg
    assert deleted_ids == ["id-qwen3"]


def test_delete_deployment_unregisters_litellm(db, monkeypatch):
    deployment = models.InferenceDeployment(
        name="to-delete",
        model_name="to-delete",
        model_source="gallery",
        namespace="inference",
        status="running",
        add_to_gateway=True,
        vllm_image="vllm/vllm-openai:latest",
    )
    db.add(deployment)
    db.commit()

    called = {}

    def _fake_remove(db_, name):
        called["name"] = name
        return True, "Unregistered 1 LiteLLM entr(y/ies) for 'to-delete'"

    monkeypatch.setattr(inference_service, "remove_model_from_gateway", _fake_remove)
    monkeypatch.setattr(litellm_client, "_is_litellm_installed", lambda db: True)
    monkeypatch.setattr(inference_service, "_run_kubectl", lambda *a, **k: (True, "ok"))

    ok, msg = inference_service.delete_deployment(
        db, "to-delete", "https://fake", "fake",
    )
    assert ok is True, msg
    assert called.get("name") == "to-delete"
    assert db.query(models.InferenceDeployment).filter_by(name="to-delete").first() is None
