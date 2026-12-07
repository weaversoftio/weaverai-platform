"""
Service for deploying and managing inference runtimes (vLLM, llama.cpp, Whisper/speaches) on Kubernetes.
"""
import logging
import os
import json
import shlex
import re
import yaml
import requests
from typing import Dict, Optional, Tuple, List, Any, Mapping, Sequence
from sqlalchemy.orm import Session
from datetime import datetime
from app import models, schemas
from app.config import settings
from app.services import litellm_client
from app.services.kubectl_runner import run_kubectl as _run_kubectl
from app.services.huggingface_service import (
    SHARED_MODELS_MOUNT_PATH,
    ensure_inference_namespace,
    resolve_hf_remote_storage,
    wait_for_hf_pvc_bound,
)

logger = logging.getLogger(__name__)
LOCAL_MODEL_MOUNT_PATH = "/models/local"
K8S_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
HF_REPO_ID_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?/[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")




def _is_valid_k8s_name(name: str) -> bool:
    value = (name or "").strip()
    return bool(value) and len(value) <= 63 and K8S_NAME_RE.fullmatch(value) is not None


def pod_container_ready_counts(pods: Sequence[Mapping[str, Any]]) -> Tuple[int, int]:
    """Sum container Ready counts from pod status rows (``ready`` like ``1/1``)."""
    ready_total = 0
    container_total = 0
    for p in pods:
        try:
            r_s, t_s = str(p.get("ready") or "0/0").split("/", 1)
            ready_total += int(r_s)
            container_total += int(t_s)
        except Exception:
            continue
    if container_total == 0 and pods:
        container_total = len(list(pods))
    return ready_total, container_total


def _safe_checker_pod_name(base_name: str) -> str:
    raw = (base_name or "model").lower()
    normalized = re.sub(r"[^a-z0-9-]", "-", raw)
    normalized = re.sub(r"-+", "-", normalized).strip("-")
    if not normalized:
        normalized = "model"
    normalized = normalized[:49].strip("-") or "model"
    return f"{normalized}-hostpath-check"


# ---------------------------------------------------------------------------
# Kubernetes manifest generators
# ---------------------------------------------------------------------------

def _generate_namespace_manifest(namespace: str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": namespace},
    }


def _generate_secret_manifest(name: str, namespace: str, request_auth_token: str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": f"{name}-request-auth-token",
            "namespace": namespace,
        },
        "type": "Opaque",
        "stringData": {
            "token": request_auth_token,
        },
    }


def _generate_pvc_manifest(name: str, namespace: str, storage_size: str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": f"{name}-model-cache",
            "namespace": namespace,
        },
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "volumeMode": "Filesystem",
            "resources": {
                "requests": {
                    "storage": storage_size,
                },
            },
        },
    }


def _wait_for_pvc_bound(
    *,
    name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout_seconds: int = 120,
) -> Tuple[bool, str]:
    pvc_name = f"{name}-model-cache"
    ok, out = _run_kubectl(
        [
            "wait",
            "--for=jsonpath={.status.phase}=Bound",
            f"pvc/{pvc_name}",
            "-n",
            namespace,
            f"--timeout={timeout_seconds}s",
        ],
        cluster_api_url,
        cluster_token,
        timeout=timeout_seconds + 15,
    )
    if ok:
        return True, f"PVC '{pvc_name}' is bound"

    ok_desc, out_desc = _run_kubectl(
        ["describe", "pvc", pvc_name, "-n", namespace],
        cluster_api_url,
        cluster_token,
    )
    detail = out_desc if ok_desc and out_desc.strip() else out
    # Some storage classes (e.g. WaitForFirstConsumer) bind only after a pod is scheduled.
    # In that case, creating the deployment is required to unblock binding.
    if "WaitForFirstConsumer" in detail:
        return True, (
            f"PVC '{pvc_name}' uses WaitForFirstConsumer; proceeding to deployment so binding can complete."
        )
    return False, (
        f"Model cache PVC '{pvc_name}' is not bound. Check StorageClass/PV provisioning in namespace '{namespace}'. "
        f"Details: {detail}"
    )


def _merge_vllm_template_extra(request: schemas.InferenceDeployRequest) -> Optional[str]:
    """Merge dedicated vLLM controls into extra_args."""
    parts: List[str] = []
    if request.inject_gpu_memory_utilization and request.gpu_memory_utilization:
        parts.append(f"--gpu-memory-utilization {request.gpu_memory_utilization}")
    merged = " ".join(parts).strip()
    extra = (request.extra_args or "").strip()
    if extra and merged:
        return f"{merged} {extra}"
    return extra or merged or None


def _gpu_safe_deployment_strategy() -> dict:
    return {
        "type": "RollingUpdate",
        "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1},
    }


def _generate_deployment_manifest(
    name: str,
    namespace: str,
    model_name: str,
    replicas: int,
    gpu_resource: str,
    gpu_count: int,
    cpu_request: str,
    cpu_limit: str,
    memory_request: str,
    memory_limit: str,
    vllm_image: str,
    model_source: str,
    target_node: Optional[str],
    local_model_path: Optional[str],
    request_auth_token: Optional[str],
    context_window: Optional[int],
    extra_args: Optional[str],
    container_port: int = 8000,
    health_path: str = "/health",
    liveness_initial_delay_seconds: int = 1800,
    liveness_period_seconds: int = 30,
    liveness_failure_threshold: int = 3,
    readiness_initial_delay_seconds: int = 30,
    readiness_period_seconds: int = 10,
    readiness_failure_threshold: int = 3,
    shm_size_limit: str = "4Gi",
    inference_runtime: str = "vllm",
    inject_llama_context: bool = False,
    inject_llama_n_gpu_layers: bool = False,
    n_gpu_layers: Optional[int] = None,
    inject_max_model_len: bool = False,
    remote_pvc_name: Optional[str] = None,
    remote_mount_path: Optional[str] = None,
) -> dict:
    """Generate a Kubernetes Deployment manifest for vLLM or llama.cpp."""

    runtime = (inference_runtime or "vllm").strip().lower()
    if runtime == "llama_cpp":
        return _generate_llama_cpp_deployment_manifest(
            name=name,
            namespace=namespace,
            model_name=model_name,
            replicas=replicas,
            gpu_resource=gpu_resource,
            gpu_count=gpu_count,
            cpu_request=cpu_request,
            cpu_limit=cpu_limit,
            memory_request=memory_request,
            memory_limit=memory_limit,
            image=vllm_image,
            model_source=model_source,
            target_node=target_node,
            local_model_path=local_model_path,
            request_auth_token=request_auth_token,
            context_window=context_window,
            extra_args=extra_args,
            container_port=container_port,
            health_path=health_path,
            liveness_initial_delay_seconds=liveness_initial_delay_seconds,
            liveness_period_seconds=liveness_period_seconds,
            liveness_failure_threshold=liveness_failure_threshold,
            readiness_initial_delay_seconds=readiness_initial_delay_seconds,
            readiness_period_seconds=readiness_period_seconds,
            readiness_failure_threshold=readiness_failure_threshold,
            shm_size_limit=shm_size_limit,
            inject_llama_context=inject_llama_context,
            inject_llama_n_gpu_layers=inject_llama_n_gpu_layers,
            n_gpu_layers=n_gpu_layers,
            remote_pvc_name=remote_pvc_name,
            remote_mount_path=remote_mount_path,
        )
    if runtime == "whisper":
        return _generate_whisper_deployment_manifest(
            name=name,
            namespace=namespace,
            model_name=model_name,
            replicas=replicas,
            gpu_resource=gpu_resource,
            gpu_count=gpu_count,
            cpu_request=cpu_request,
            cpu_limit=cpu_limit,
            memory_request=memory_request,
            memory_limit=memory_limit,
            image=vllm_image,
            target_node=target_node,
            request_auth_token=request_auth_token,
            container_port=container_port,
            health_path=health_path,
            liveness_initial_delay_seconds=liveness_initial_delay_seconds,
            liveness_period_seconds=liveness_period_seconds,
            liveness_failure_threshold=liveness_failure_threshold,
            readiness_initial_delay_seconds=readiness_initial_delay_seconds,
            readiness_period_seconds=readiness_period_seconds,
            readiness_failure_threshold=readiness_failure_threshold,
            model_source=model_source,
            local_model_path=local_model_path,
        )

    # ---- vLLM ----
    serve_target = LOCAL_MODEL_MOUNT_PATH if model_source == "local" and local_model_path else model_name
    serve_args = f"vllm serve {serve_target}"
    if inject_max_model_len and context_window:
        serve_args += f" --max-model-len {int(context_window)}"
    if request_auth_token:
        serve_args += " --api-key \"$VLLM_API_KEY\""
    if extra_args:
        serve_args += f" {extra_args}"
    startup_script = "\n".join(
        [
            'echo "=== vLLM startup: nvidia-smi ==="',
            'if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi || true; else echo "nvidia-smi not found"; fi',
            'echo "=== vLLM startup: serve command ==="',
            f"echo {shlex.quote(serve_args)}",
            'echo "=== vLLM startup: serve output ==="',
            f"exec {serve_args}",
        ]
    )

    volume_mounts: List[Dict[str, Any]]
    if model_source == "local":
        volume_mounts = [
            {"name": "model-cache", "mountPath": "/root/.cache/huggingface"},
            {"name": "shm", "mountPath": "/dev/shm"},
        ]
        volumes = [
            {"name": "model-cache", "emptyDir": {}},
            {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": shm_size_limit}},
        ]
    else:
        # Per-model PVC at repo path + writable HuggingFace cache
        mp = remote_mount_path or SHARED_MODELS_MOUNT_PATH
        pvc = remote_pvc_name or ""
        volume_mounts = [
            {"name": "model-cache", "mountPath": mp},
            {"name": "hf-cache", "mountPath": "/root/.cache/huggingface"},
            {"name": "shm", "mountPath": "/dev/shm"},
        ]
        volumes = [
            {"name": "model-cache", "persistentVolumeClaim": {"claimName": pvc}},
            {"name": "hf-cache", "emptyDir": {}},
            {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": shm_size_limit}},
        ]
    if model_source == "local" and local_model_path:
        volume_mounts.append({"name": "local-model-hostpath", "mountPath": "/models/local", "readOnly": True})
        volumes.append({
            "name": "local-model-hostpath",
            "hostPath": {"path": local_model_path, "type": "Directory"},
        })

    container: Dict[str, Any] = {
        "name": "vllm",
        "image": vllm_image,
        "command": ["/bin/sh", "-c"],
        "args": [startup_script],
        "ports": [{"containerPort": container_port}],
        "resources": {
            "requests": {"cpu": cpu_request, "memory": memory_request},
            "limits": {"cpu": cpu_limit, "memory": memory_limit},
        },
        "volumeMounts": volume_mounts,
        "livenessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": liveness_initial_delay_seconds,
            "periodSeconds": liveness_period_seconds,
            "failureThreshold": liveness_failure_threshold,
        },
        "readinessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": readiness_initial_delay_seconds,
            "periodSeconds": readiness_period_seconds,
            "failureThreshold": readiness_failure_threshold,
        },
    }

    container["resources"]["requests"][gpu_resource] = str(gpu_count)
    container["resources"]["limits"][gpu_resource] = str(gpu_count)

    if request_auth_token:
        container["env"] = [
            {
                "name": "VLLM_API_KEY",
                "valueFrom": {
                    "secretKeyRef": {"name": f"{name}-request-auth-token", "key": "token"},
                },
            }
        ]

    pod_spec: Dict[str, Any] = {"containers": [container], "volumes": volumes}
    if target_node:
        pod_spec["nodeName"] = target_node

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app": name,
                "app.kubernetes.io/name": name,
                "app.kubernetes.io/managed-by": "weaverai",
                "weaverai.io/type": "inference",
            },
        },
        "spec": {
            "replicas": replicas,
            "strategy": _gpu_safe_deployment_strategy(),
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": pod_spec,
            },
        },
    }


def _generate_llama_cpp_deployment_manifest(
    *,
    name: str,
    namespace: str,
    model_name: str,
    replicas: int,
    gpu_resource: str,
    gpu_count: int,
    cpu_request: str,
    cpu_limit: str,
    memory_request: str,
    memory_limit: str,
    image: str,
    model_source: str,
    target_node: Optional[str],
    local_model_path: Optional[str],
    request_auth_token: Optional[str],
    context_window: Optional[int],
    extra_args: Optional[str],
    container_port: int,
    health_path: str,
    liveness_initial_delay_seconds: int,
    liveness_period_seconds: int,
    liveness_failure_threshold: int,
    readiness_initial_delay_seconds: int,
    readiness_period_seconds: int,
    readiness_failure_threshold: int,
    shm_size_limit: str,
    inject_llama_context: bool,
    inject_llama_n_gpu_layers: bool,
    n_gpu_layers: Optional[int],
    remote_pvc_name: Optional[str] = None,
    remote_mount_path: Optional[str] = None,
) -> dict:
    model_path = model_name
    if model_source == "local" and local_model_path:
        model_path = model_name if model_name.startswith("/") else f"{LOCAL_MODEL_MOUNT_PATH}/{model_name}"

    parts = [
        "exec /app/llama-server",
        f"-m {shlex.quote(model_path)}",
        "--host 0.0.0.0",
        f"--port {int(container_port)}",
    ]
    if inject_llama_context and context_window:
        parts.append(f"-c {int(context_window)}")
    if inject_llama_n_gpu_layers and n_gpu_layers is not None:
        parts.append(f"--n-gpu-layers {int(n_gpu_layers)}")
    if request_auth_token:
        parts.append('--api-key "$REQUEST_AUTH_TOKEN"')
    if extra_args:
        parts.append(extra_args)
    serve_cmd = " ".join(parts)

    volume_mounts: List[Dict[str, Any]] = [
        {"name": "shm", "mountPath": "/dev/shm"},
    ]
    volumes: List[Dict[str, Any]] = [
        {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": shm_size_limit}},
    ]
    if model_source == "local" and local_model_path:
        volume_mounts.insert(0, {"name": "local-model-hostpath", "mountPath": "/models/local", "readOnly": True})
        volumes.insert(0, {
            "name": "local-model-hostpath",
            "hostPath": {"path": local_model_path, "type": "Directory"},
        })
    else:
        mp = remote_mount_path or SHARED_MODELS_MOUNT_PATH
        pvc = remote_pvc_name or ""
        volume_mounts.insert(0, {"name": "model-cache", "mountPath": mp, "readOnly": True})
        volumes.insert(0, {"name": "model-cache", "persistentVolumeClaim": {"claimName": pvc}})

    container: Dict[str, Any] = {
        "name": "llama-cpp",
        "image": image,
        "command": ["/bin/sh", "-c"],
        "args": [serve_cmd],
        "ports": [{"containerPort": container_port}],
        "resources": {
            "requests": {"cpu": cpu_request, "memory": memory_request},
            "limits": {"cpu": cpu_limit, "memory": memory_limit},
        },
        "volumeMounts": volume_mounts,
        "livenessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": liveness_initial_delay_seconds,
            "periodSeconds": liveness_period_seconds,
            "failureThreshold": liveness_failure_threshold,
        },
        "readinessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": readiness_initial_delay_seconds,
            "periodSeconds": readiness_period_seconds,
            "failureThreshold": readiness_failure_threshold,
        },
    }
    container["resources"]["requests"][gpu_resource] = str(gpu_count)
    container["resources"]["limits"][gpu_resource] = str(gpu_count)

    if request_auth_token:
        container["env"] = [
            {
                "name": "REQUEST_AUTH_TOKEN",
                "valueFrom": {
                    "secretKeyRef": {"name": f"{name}-request-auth-token", "key": "token"},
                },
            }
        ]

    pod_spec: Dict[str, Any] = {"containers": [container], "volumes": volumes}
    if target_node:
        pod_spec["nodeName"] = target_node

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app": name,
                "app.kubernetes.io/name": name,
                "app.kubernetes.io/managed-by": "weaverai",
                "weaverai.io/type": "inference",
            },
        },
        "spec": {
            "replicas": replicas,
            "strategy": _gpu_safe_deployment_strategy(),
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": pod_spec,
            },
        },
    }


def _generate_whisper_deployment_manifest(
    *,
    name: str,
    namespace: str,
    model_name: str,
    replicas: int,
    gpu_resource: str,
    gpu_count: int,
    cpu_request: str,
    cpu_limit: str,
    memory_request: str,
    memory_limit: str,
    image: str,
    target_node: Optional[str],
    request_auth_token: Optional[str],
    container_port: int,
    health_path: str,
    liveness_initial_delay_seconds: int,
    liveness_period_seconds: int,
    liveness_failure_threshold: int,
    readiness_initial_delay_seconds: int,
    readiness_period_seconds: int,
    readiness_failure_threshold: int,
    model_source: str = "remote",
    local_model_path: Optional[str] = None,
) -> dict:
    """speaches (faster-whisper) is purely env-var configured; no CLI command to build."""
    device = "cuda" if gpu_count > 0 else "cpu"
    env: List[Dict[str, Any]] = [
        {"name": "WHISPER__INFERENCE_DEVICE", "value": device},
        # NOTE: verified against speaches built 2025-09-19 — that image's Config has no
        # preload_models field, so pydantic drops this and it is a no-op. Kept because it
        # is harmless and still honoured by older/newer builds that do support it. Two
        # consequences: the pod reports Ready without ever loading a model, and for
        # non-local sources nothing populates the cache (that build also refuses to
        # auto-download on a transcription request — the model must be installed once via
        # POST /v1/models/<repo id>). The local host-path flow is unaffected: speaches
        # picks a pre-seeded cache up directly.
        {"name": "PRELOAD_MODELS", "value": json.dumps([model_name])},
        {"name": "UVICORN_PORT", "value": str(container_port)},
    ]
    if request_auth_token:
        env.append({
            "name": "API_KEY",
            "valueFrom": {
                "secretKeyRef": {"name": f"{name}-request-auth-token", "key": "token"},
            },
        })

    if model_source == "local" and local_model_path:
        # host dir must already be a HuggingFace hub cache (models--org--repo/snapshots/...);
        # HF_HUB_OFFLINE forces speaches to use it as-is instead of silently downloading.
        env.append({"name": "HF_HUB_OFFLINE", "value": "1"})
        # HOME must be explicit: huggingface_hub derives its cache root from $HOME at
        # import time, and if the CRI passwd lookup yields "/" the mount below is
        # silently bypassed — which surfaces as an offline-download crash that reads
        # exactly like a missing model.
        env.append({"name": "HOME", "value": "/home/ubuntu"})
        volume_mounts = [{
            "name": "hf-cache-hostpath",
            "mountPath": "/home/ubuntu/.cache/huggingface/hub",
            # Writable on purpose. HF_HUB_OFFLINE avoids the .locks directory on the
            # happy path, but any incidental makedirs/.no_exist write would otherwise
            # crash the pod, and we cannot test that against a customer's cache layout.
            "readOnly": False,
        }]
        volumes = [{
            "name": "hf-cache-hostpath",
            "hostPath": {"path": local_model_path, "type": "Directory"},
        }]
    else:
        volume_mounts = [{"name": "hf-cache", "mountPath": "/home/ubuntu/.cache/huggingface/hub"}]
        volumes = [{"name": "hf-cache", "persistentVolumeClaim": {"claimName": f"{name}-model-cache"}}]

    container: Dict[str, Any] = {
        "name": "whisper",
        "image": image,
        "ports": [{"containerPort": container_port}],
        "env": env,
        "resources": {
            "requests": {"cpu": cpu_request, "memory": memory_request},
            "limits": {"cpu": cpu_limit, "memory": memory_limit},
        },
        "volumeMounts": volume_mounts,
        "livenessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": liveness_initial_delay_seconds,
            "periodSeconds": liveness_period_seconds,
            "failureThreshold": liveness_failure_threshold,
        },
        "readinessProbe": {
            "httpGet": {"path": health_path, "port": container_port},
            "initialDelaySeconds": readiness_initial_delay_seconds,
            "periodSeconds": readiness_period_seconds,
            "failureThreshold": readiness_failure_threshold,
        },
    }
    if gpu_count > 0:
        container["resources"]["requests"][gpu_resource] = str(gpu_count)
        container["resources"]["limits"][gpu_resource] = str(gpu_count)

    pod_spec: Dict[str, Any] = {"containers": [container], "volumes": volumes}
    if target_node:
        pod_spec["nodeName"] = target_node

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app": name,
                "app.kubernetes.io/name": name,
                "app.kubernetes.io/managed-by": "weaverai",
                "weaverai.io/type": "inference",
            },
        },
        "spec": {
            "replicas": replicas,
            "strategy": _gpu_safe_deployment_strategy(),
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": pod_spec,
            },
        },
    }


def _generate_service_manifest(name: str, namespace: str, service_port: int = 8000, target_port: int = 8000) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app": name,
                "weaverai.io/type": "inference",
            },
        },
        "spec": {
            "selector": {"app": name},
            "ports": [
                {
                    "name": "http",
                    "protocol": "TCP",
                    "port": service_port,
                    "targetPort": target_port,
                }
            ],
            "type": "ClusterIP",
        },
    }


def _is_httproute_crd_missing(message: str) -> bool:
    """True when kubectl failed because Gateway API HTTPRoute CRDs are absent."""
    lower = (message or "").lower()
    return (
        'no matches for kind "httproute"' in lower
        or "ensure crds are installed" in lower
        or 'doesn\'t have a resource type "httproute"' in lower
        or 'does not have a resource type "httproute"' in lower
    )


def _generate_httproute_manifest(
    name: str,
    namespace: str,
    hostname: str,
    gateway_name: str,
    gateway_namespace: str,
    backend_port: int = 8000,
) -> dict:
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {
            "name": f"{name}-route",
            "namespace": namespace,
        },
        "spec": {
            "parentRefs": [
                {
                    "name": gateway_name,
                    "namespace": gateway_namespace,
                }
            ],
            "hostnames": [hostname],
            "rules": [
                {
                    "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                    "backendRefs": [
                        {
                            "name": name,
                            "port": int(backend_port),
                        }
                    ],
                }
            ],
        },
    }


# ---------------------------------------------------------------------------
# Gallery deploy
# ---------------------------------------------------------------------------

def _deploy_gallery_model(
    db: Session,
    request: schemas.InferenceDeployRequest,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str, Optional[models.InferenceDeployment]]:
    from app.services import model_gallery_service as gallery_svc
    from app.services.deployment_profiles import apply_profile_defaults, get_profile

    gallery_name = (request.gallery_model_name or "").strip()
    target_node = (request.target_node or "").strip()
    directory_name, k8s_from_name, host_path, err = gallery_svc.resolve_gallery_deploy_context(
        gallery_name, target_node,
    )
    if err:
        return False, err, None

    deploy_name = (request.name or "").strip() or (k8s_from_name or "")
    if not _is_valid_k8s_name(deploy_name):
        return False, "Deployment name must be a valid Kubernetes name", None

    if request.local_model_path:
        return False, "local_model_path must not be supplied for gallery source", None

    runtime = (request.inference_runtime or "vllm").strip().lower()
    if runtime != "vllm":
        return False, "Gallery deployments currently support inference_runtime=vllm only", None

    profile_key = (request.deployment_profile or "").strip() or None
    profile = get_profile(profile_key) if profile_key else None
    if profile_key and not profile:
        return False, f"Unknown deployment profile '{profile_key}'", None

    cpu_request = request.cpu_request
    cpu_limit = request.cpu_limit
    memory_request = request.memory_request
    memory_limit = request.memory_limit
    gpu_count = request.gpu_count
    stored_extra = request.extra_args
    if profile:
        filled = apply_profile_defaults(
            profile=profile,
            cpu_request=cpu_request,
            cpu_limit=cpu_limit,
            memory_request=memory_request,
            memory_limit=memory_limit,
            gpu_count=gpu_count,
            extra_args=stored_extra,
        )
        cpu_request = filled["cpu_request"]
        cpu_limit = filled["cpu_limit"]
        memory_request = filled["memory_request"]
        memory_limit = filled["memory_limit"]
        gpu_count = filled["gpu_count"]
        stored_extra = filled["extra_args"]

    if request.inject_max_model_len and request.context_window:
        prefix = f"--max-model-len {int(request.context_window)}"
        stored_extra = f"{prefix} {(stored_extra or '').strip()}".strip()

    pinning = bool(request.gpu_pinning_enabled)
    if pinning and request.gpu_device_index is None:
        return False, "gpu_device_index is required when GPU pinning is enabled", None

    deployment = models.InferenceDeployment(
        name=deploy_name,
        model_name=directory_name or gallery_name,
        model_source="gallery",
        target_node=target_node,
        local_model_path=host_path,
        namespace=request.namespace,
        replicas=request.replicas,
        gpu_resource=request.gpu_resource or "nvidia.com/gpu",
        gpu_count=int(gpu_count or 0),
        cpu_request=cpu_request,
        cpu_limit=cpu_limit,
        memory_request=memory_request,
        memory_limit=memory_limit,
        request_auth_token=request.request_auth_token,
        add_to_gateway=bool(request.add_to_gateway),
        context_window=int(request.context_window or 8192),
        extra_args=stored_extra,
        env_vars=request.env_vars,
        vllm_image=gallery_svc.resolve_gallery_vllm_source_image(int(gpu_count or 0), db=db),
        inference_runtime="vllm",
        container_port=int(request.container_port or 8000),
        service_port=int(request.service_port or request.container_port or 8000),
        status="deploying",
        deployment_profile=profile_key,
        gpu_pinning_enabled=pinning,
        gpu_device_index=request.gpu_device_index,
        gpu_device_uuid=request.gpu_device_uuid,
        cdi_device=request.cdi_device,
        runtime_class_name=(request.runtime_class_name or "nvidia") if pinning else None,
    )
    db.add(deployment)
    db.commit()
    db.refresh(deployment)

    logs: List[str] = []
    try:
        model_entry, find_err = gallery_svc.find_gallery_model(
            db, cluster_api_url, cluster_token, target_node, directory_name or "", request.namespace,
        )
        logs.append(f"[gallery preflight] lookup on node {target_node}")
        if find_err:
            raise RuntimeError(find_err)
        if not model_entry or not model_entry.get("valid"):
            errors = (model_entry or {}).get("validation_errors") or ["model invalid or missing"]
            raise RuntimeError(f"Gallery model not ready: {'; '.join(errors)}")

        _, vllm_info = gallery_svc.check_vllm_image_on_node(
            cluster_api_url, cluster_token, target_node, request.namespace,
            gpu_count=int(gpu_count or 0), db=db,
        )
        logs.append(f"[gallery vllm image] present={vllm_info.get('present')}")
        if not vllm_info.get("present"):
            raise RuntimeError(
                f"vLLM runtime image '{vllm_info.get('image')}' not found on node '{target_node}'"
            )

        tag_ok, runtime_image, tag_msg = gallery_svc.ensure_compat_image_tag(
            cluster_api_url, cluster_token, target_node, directory_name or "", request.namespace,
            gpu_count=int(gpu_count or 0), db=db,
        )
        logs.append(f"[gallery image] {tag_msg}")
        if not tag_ok:
            raise RuntimeError(tag_msg)
        deployment.vllm_image = runtime_image

        ns_yaml = yaml.dump(_generate_namespace_manifest(request.namespace))
        ok, out = _run_kubectl(["apply", "-f", "-"], cluster_api_url, cluster_token, stdin_data=ns_yaml)
        logs.append(f"[ensure namespace] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create namespace: {out}")

        use_shared = gallery_svc._shared_vllm_secret_exists(  # noqa: SLF001
            request.namespace, cluster_api_url, cluster_token,
        )
        per_deploy_secret: Optional[str] = None
        if request.request_auth_token and not use_shared:
            secret_yaml = yaml.dump(_generate_secret_manifest(
                deploy_name, request.namespace, request.request_auth_token,
            ))
            ok, out = _run_kubectl(["apply", "-f", "-"], cluster_api_url, cluster_token, stdin_data=secret_yaml)
            logs.append(f"[create secret] {out}")
            if not ok:
                raise RuntimeError(f"Failed to create secret: {out}")
            per_deploy_secret = f"{deploy_name}-request-auth-token"

        dep_manifest = gallery_svc.generate_gallery_vllm_deployment(
            name=deploy_name,
            namespace=request.namespace,
            directory_name=directory_name or "",
            host_path=host_path or "",
            target_node=target_node,
            replicas=request.replicas,
            gpu_resource=request.gpu_resource or "nvidia.com/gpu",
            gpu_count=int(gpu_count or 0),
            cpu_request=cpu_request or "2",
            cpu_limit=cpu_limit or "8",
            memory_request=memory_request or "8Gi",
            memory_limit=memory_limit or "16Gi",
            vllm_image=runtime_image,
            extra_args=stored_extra,
            env_vars=request.env_vars,
            container_port=int(request.container_port or 8000),
            use_shared_secret=use_shared,
            per_deploy_secret_name=per_deploy_secret,
            gpu_pinning_enabled=pinning,
            gpu_device_index=request.gpu_device_index,
            gpu_device_uuid=request.gpu_device_uuid,
            cdi_device=request.cdi_device,
            runtime_class_name=request.runtime_class_name or "nvidia",
        )
        ok, out = _run_kubectl(
            ["apply", "-f", "-"], cluster_api_url, cluster_token,
            stdin_data=yaml.dump(dep_manifest),
        )
        logs.append(f"[create deployment] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create deployment: {out}")

        service_port = int(request.service_port or request.container_port or 8000)
        target_port = int(request.container_port or 8000)
        svc_yaml = yaml.dump(_generate_service_manifest(
            deploy_name, request.namespace, service_port=service_port, target_port=target_port,
        ))
        ok, out = _run_kubectl(["apply", "-f", "-"], cluster_api_url, cluster_token, stdin_data=svc_yaml)
        logs.append(f"[create service] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create service: {out}")

        # Don't block the request on the pod actually becoming ready — vLLM
        # startup (model load + engine init) can take tens of seconds. The
        # Deployment/Service are already applied at this point, so return now
        # with status "deploying"; the frontend polls live status separately
        # (GET /{name}/status queries Kubernetes directly) and reflects
        # readiness on its own once the rollout actually finishes.
        logs.append("[rollout] Deployment created; not waiting for readiness (polled separately)")
        _cp = int(request.container_port or 8000)
        deployment.api_endpoint = f"{deploy_name}.{request.namespace}.svc.cluster.local:{_cp}"
        deployment.deployment_logs = "\n".join(logs)
        db.commit()
        db.refresh(deployment)

        if request.create_external_access:
            hr_ok, hr_msg = create_httproute(
                db=db,
                name=deploy_name,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                hostname=request.external_hostname,
            )
            logs.append(f"[external access] {hr_msg}")
            if not hr_ok:
                # Do not set error_message — the Deployment itself succeeded.
                # Transient attribute for the deploy API response toast.
                object.__setattr__(deployment, "_external_access_error", hr_msg)
            deployment.deployment_logs = "\n".join(logs)
            db.commit()
            db.refresh(deployment)

        if request.add_to_gateway:
            if litellm_client._is_litellm_installed(db):
                gw_ok, gw_msg, gw_resp = add_model_to_gateway(db, deploy_name)
                logs.append(f"[add to gateway] {gw_msg}")
                if gw_ok:
                    logs.append(f"[add to gateway response] {json.dumps(gw_resp) if gw_resp else '{}'}")
            else:
                logs.append("[add to gateway] skipped: LiteLLM is not installed")
            deployment.deployment_logs = "\n".join(logs)
            db.commit()
            db.refresh(deployment)

        return True, "Gallery deployment is ready", deployment

    except Exception as exc:
        deployment.status = "failed"
        deployment.error_message = str(exc)
        deployment.deployment_logs = "\n".join(logs)
        db.commit()
        db.refresh(deployment)
        return False, str(exc), deployment


# ---------------------------------------------------------------------------
# Core service functions
# ---------------------------------------------------------------------------

def deploy_model(
    db: Session,
    request: schemas.InferenceDeployRequest,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str, Optional[models.InferenceDeployment]]:
    """
    Deploy a new inference model (vLLM or llama.cpp) to the Kubernetes cluster.

    Returns (success, message, deployment_record).
    """
    # Check for duplicate name
    if not _is_valid_k8s_name(request.name):
        return (
            False,
            "Deployment name must be a valid Kubernetes name (lowercase letters, numbers, and hyphens only; max 63 chars).",
            None,
        )

    existing = db.query(models.InferenceDeployment).filter(
        models.InferenceDeployment.name == request.name
    ).first()
    if existing:
        return False, f"Deployment '{request.name}' already exists", None

    model_source = (request.model_source or "remote").strip().lower()
    if model_source == "gallery":
        return _deploy_gallery_model(
            db=db,
            request=request,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
        )

    if request.model_source == "local":
        if not request.local_model_path:
            return False, "Local model path is required for local source", None
        if not request.target_node:
            return False, "Target node is required for local source", None
    if request.model_source != "local" and not request.model_name:
        return False, "Model name is required", None

    runtime = (request.inference_runtime or "vllm").strip().lower()
    if runtime not in ("vllm", "llama_cpp", "whisper"):
        return False, f"Unsupported inference_runtime: {runtime}", None

    if runtime == "llama_cpp":
        mn = (request.model_name or "").strip()
        if not mn.endswith(".gguf"):
            return (
                False,
                "llama.cpp requires model_name to be a path ending in .gguf (cluster or /models/local/...).",
                None,
            )

    if runtime == "whisper" and not (request.model_name or "").strip():
        return (
            False,
            "Whisper requires model_name (a Hugging Face repo id) for both remote and local model source.",
            None,
        )

    if (
        runtime == "whisper"
        and request.model_source == "local"
        and not HF_REPO_ID_RE.match((request.model_name or "").strip())
    ):
        return (
            False,
            "Whisper local source requires model_name to be a plain Hugging Face repo id "
            "(letters, digits, '.', '_', '-', in the form 'org/repo').",
            None,
        )

    resolved_model_name = request.model_name or (LOCAL_MODEL_MOUNT_PATH if request.model_source == "local" else request.local_model_path)

    merged_extra = None
    if runtime == "vllm":
        merged_extra = _merge_vllm_template_extra(request)
    stored_extra = merged_extra if merged_extra else request.extra_args

    resolved_image = (request.vllm_image or "").strip()
    if not resolved_image:
        if runtime == "llama_cpp":
            resolved_image = "ghcr.io/ggml-org/llama.cpp:full-cuda"
        elif runtime == "whisper":
            resolved_image = (
                "ghcr.io/speaches-ai/speaches:latest-cuda"
                if (request.gpu_count or 0) > 0
                else "ghcr.io/speaches-ai/speaches:latest-cpu"
            )
        else:
            resolved_image = "vllm/vllm-openai:latest"

    remote_pvc_name: Optional[str] = None
    remote_mount_path: Optional[str] = None
    if runtime != "whisper" and request.model_source != "local":
        remote_pvc_name, remote_mount_path, err_storage = resolve_hf_remote_storage(
            resolved_model_name or "",
            request.hf_repo_id,
            request.model_pvc_name,
        )
        if err_storage:
            return False, err_storage, None

    # Create DB record
    deployment = models.InferenceDeployment(
        name=request.name,
        model_name=resolved_model_name,
        model_source=request.model_source or "remote",
        target_node=request.target_node,
        local_model_path=request.local_model_path,
        hf_repo_id=request.hf_repo_id,
        model_pvc_name=request.model_pvc_name,
        namespace=request.namespace,
        replicas=request.replicas,
        gpu_resource=request.gpu_resource,
        gpu_count=request.gpu_count,
        cpu_request=request.cpu_request,
        cpu_limit=request.cpu_limit,
        memory_request=request.memory_request,
        memory_limit=request.memory_limit,
        storage_size=request.storage_size,
        request_auth_token=request.request_auth_token,
        add_to_gateway=bool(request.add_to_gateway),
        context_window=(int(request.context_window) if request.context_window is not None else 8192),
        extra_args=stored_extra,
        vllm_image=resolved_image,
        inference_runtime=runtime,
        inject_llama_context=bool(request.inject_llama_context),
        inject_llama_n_gpu_layers=bool(request.inject_llama_n_gpu_layers),
        n_gpu_layers=request.n_gpu_layers,
        inject_max_model_len=bool(request.inject_max_model_len),
        container_port=int(request.container_port or 8000),
        service_port=int(request.service_port or request.container_port or 8000),
        status="deploying",
    )
    db.add(deployment)
    db.commit()
    db.refresh(deployment)

    logs = []

    try:
        if request.model_source == "local":
            expected_subpath = (
                f"models--{(request.model_name or '').strip().replace('/', '--')}"
                if runtime == "whisper"
                else None
            )
            ok_path, path_msg = _validate_local_model_host_path(
                name=request.name,
                namespace=request.namespace,
                target_node=request.target_node or "",
                host_path=request.local_model_path or "",
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                expected_subpath=expected_subpath,
            )
            logs.append(f"[local path preflight] {path_msg}")
            if not ok_path:
                raise RuntimeError(path_msg)

        # 1. Ensure namespace
        ns_yaml = yaml.dump(_generate_namespace_manifest(request.namespace))
        ok, out = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url, cluster_token,
            stdin_data=ns_yaml,
        )
        logs.append(f"[ensure namespace] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create namespace: {out}")

        # 2. Create Secret (if request auth token provided)
        if request.request_auth_token:
            secret_yaml = yaml.dump(_generate_secret_manifest(
                request.name, request.namespace, request.request_auth_token
            ))
            ok, out = _run_kubectl(
                ["apply", "-f", "-"],
                cluster_api_url, cluster_token,
                stdin_data=secret_yaml,
            )
            logs.append(f"[create secret] {out}")
            if not ok:
                raise RuntimeError(f"Failed to create secret: {out}")

        # 3. Model storage: whisper gets its own persistent HF-cache PVC; vLLM/llama.cpp
        #    (remote) use the shared per-repo PVC; local sources (any runtime) need neither.
        if runtime == "whisper" and request.model_source != "local":
            pvc_yaml = yaml.dump(_generate_pvc_manifest(
                request.name, request.namespace, request.storage_size or "50Gi"
            ))
            ok_pvc, out_pvc = _run_kubectl(
                ["apply", "-f", "-"],
                cluster_api_url, cluster_token,
                stdin_data=pvc_yaml,
            )
            logs.append(f"[create model cache pvc] {out_pvc}")
            if not ok_pvc:
                raise RuntimeError(f"Failed to create model cache PVC: {out_pvc}")
            ok_w, msg_w = _wait_for_pvc_bound(
                name=request.name,
                namespace=request.namespace,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
            )
            logs.append(f"[wait model cache pvc] {msg_w}")
            if not ok_w:
                raise RuntimeError(msg_w)
        elif request.model_source != "local":
            ok_ensure, msg_ensure = ensure_inference_namespace(
                namespace=request.namespace,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
            )
            logs.append(f"[ensure inference namespace] {msg_ensure}")
            if not ok_ensure:
                raise RuntimeError(msg_ensure)
            ok_w, msg_w = wait_for_hf_pvc_bound(
                remote_pvc_name or "",
                request.namespace,
                cluster_api_url,
                cluster_token,
                timeout_seconds=300,
            )
            logs.append(f"[wait hf model pvc] {msg_w}")
            if not ok_w:
                raise RuntimeError(msg_w)
        else:
            logs.append("[hf model pvc] skipped for local model source")

        # 4. Create Deployment
        dep_yaml = yaml.dump(_generate_deployment_manifest(
            name=request.name,
            namespace=request.namespace,
            model_name=resolved_model_name or "",
            replicas=request.replicas,
            gpu_resource=request.gpu_resource or "nvidia.com/gpu",
            gpu_count=request.gpu_count,
            cpu_request=request.cpu_request or "2",
            cpu_limit=request.cpu_limit or "10",
            memory_request=request.memory_request or "6Gi",
            memory_limit=request.memory_limit or "20Gi",
            vllm_image=resolved_image,
            model_source=deployment.model_source or "remote",
            target_node=deployment.target_node,
            local_model_path=deployment.local_model_path,
            request_auth_token=request.request_auth_token,
            context_window=(int(request.context_window) if request.context_window is not None else 8192),
            extra_args=stored_extra,
            container_port=int(request.container_port or 8000),
            health_path=request.health_path or "/health",
            liveness_initial_delay_seconds=int(request.liveness_initial_delay_seconds or 1800),
            liveness_period_seconds=int(request.liveness_period_seconds or 30),
            liveness_failure_threshold=int(request.liveness_failure_threshold or 3),
            readiness_initial_delay_seconds=int(request.readiness_initial_delay_seconds or 30),
            readiness_period_seconds=int(request.readiness_period_seconds or 10),
            readiness_failure_threshold=int(request.readiness_failure_threshold or 3),
            shm_size_limit=request.shm_size_limit or "4Gi",
            inference_runtime=runtime,
            inject_llama_context=bool(request.inject_llama_context),
            inject_llama_n_gpu_layers=bool(request.inject_llama_n_gpu_layers),
            n_gpu_layers=request.n_gpu_layers,
            inject_max_model_len=bool(request.inject_max_model_len),
            remote_pvc_name=remote_pvc_name,
            remote_mount_path=remote_mount_path,
        ))
        ok, out = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url, cluster_token,
            stdin_data=dep_yaml,
        )
        logs.append(f"[create deployment] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create deployment: {out}")

        # 5. Create Service
        service_port = int(request.service_port or request.container_port or 8000)
        target_port = int(request.container_port or 8000)
        svc_yaml = yaml.dump(_generate_service_manifest(request.name, request.namespace, service_port=service_port, target_port=target_port))
        ok, out = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url, cluster_token,
            stdin_data=svc_yaml,
        )
        logs.append(f"[create service] {out}")
        if not ok:
            raise RuntimeError(f"Failed to create service: {out}")

        # Update DB
        deployment.status = "running"
        _cp = int(request.container_port or 8000)
        deployment.api_endpoint = f"{request.name}.{request.namespace}.svc.cluster.local:{_cp}"
        deployment.deployment_logs = "\n".join(logs)
        db.commit()
        db.refresh(deployment)

        # Local-source models register too. The gateway call has no source-specific
        # logic, and excluding them silently stranded exactly the air-gapped installs
        # that can only use a local path — the deploy reported success while the model
        # never reached LiteLLM, with nothing in deployment_logs to say so.
        if request.add_to_gateway:
            if litellm_client._is_litellm_installed(db):
                gw_ok, gw_msg, gw_resp = add_model_to_gateway(db, request.name)
                logs.append(f"[add to gateway] {gw_msg}")
                if gw_ok:
                    logs.append(f"[add to gateway response] {json.dumps(gw_resp) if gw_resp else '{}'}")
            else:
                logs.append("[add to gateway] skipped: LiteLLM is not installed")
            deployment.deployment_logs = "\n".join(logs)
            db.commit()
            db.refresh(deployment)

        return True, "Deployment created successfully", deployment

    except Exception as e:
        deployment.status = "failed"
        deployment.error_message = str(e)
        deployment.deployment_logs = "\n".join(logs)
        db.commit()
        db.refresh(deployment)
        return False, str(e), deployment


def list_deployments(db: Session) -> List[models.InferenceDeployment]:
    """List all inference deployments from DB."""
    rows = db.query(models.InferenceDeployment).order_by(
        models.InferenceDeployment.created_at.desc()
    ).all()
    cleared = False
    for deployment in rows:
        if _is_httproute_crd_missing(deployment.error_message or ""):
            deployment.error_message = None
            cleared = True
    if cleared:
        db.commit()
    return rows


def _monitoring_runtime_to_platform(runtime: str) -> str:
    if runtime == "whisper":
        return "whisper"
    if runtime == "llama_cpp":
        return "llama_cpp"
    return "vllm"


def _health_to_status(health: str) -> str:
    mapping = {
        "healthy": "running",
        "degraded": "running",
        "starting": "starting",
        "stopped": "stopped",
        "unhealthy": "failed",
    }
    return mapping.get((health or "").lower(), "pending")


def _obj_field(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _workload_primary_image(workload: Mapping[str, Any]) -> str:
    containers = workload.get("containers") or []
    if not containers:
        return ""
    return str(_obj_field(containers[0], "image", "") or "")


def _workload_to_deploy_response(workload: Mapping[str, Any]) -> schemas.InferenceDeployResponse:
    name = str(workload.get("name") or "")
    namespace = str(workload.get("namespace") or "inference")
    svc = str(workload.get("service_name") or name)
    port = int(workload.get("port") or 8000)
    gpu_count_raw = workload.get("gpu_count")
    try:
        gpu_count = int(float(gpu_count_raw or 0))
    except (TypeError, ValueError):
        gpu_count = 0
    hostname = workload.get("external_hostname")
    external = f"https://{hostname}" if hostname else None
    return schemas.InferenceDeployResponse(
        id=None,
        name=name,
        model_name=name,
        model_source="cluster",
        target_node=workload.get("node_name"),
        namespace=namespace,
        replicas=int(workload.get("desired") or 0),
        gpu_resource=workload.get("gpu_resource") or "nvidia.com/gpu",
        gpu_count=gpu_count,
        context_window=int(workload.get("max_context_tokens") or 8192),
        vllm_image=_workload_primary_image(workload),
        inference_runtime=_monitoring_runtime_to_platform(str(workload.get("runtime") or "")),
        container_port=port,
        service_port=port,
        status=_health_to_status(str(workload.get("health") or "")),
        api_endpoint=f"http://{svc}.{namespace}.svc:{port}",
        external_endpoint=external,
        platform_managed=False,
    )


def _db_row_to_deploy_response(row: models.InferenceDeployment) -> schemas.InferenceDeployResponse:
    data = schemas.InferenceDeployResponse.model_validate(row)
    return data.model_copy(update={"platform_managed": True})


def list_deployments_for_api(db: Session) -> List[schemas.InferenceDeployResponse]:
    """DB-managed deployments plus labeled cluster workloads (Monitoring discovery)."""
    rows = list_deployments(db)
    out: List[schemas.InferenceDeployResponse] = [_db_row_to_deploy_response(r) for r in rows]
    managed = {(r.namespace or "inference", r.name) for r in rows}
    from app.services.inference_monitoring_service import discover_labeled_workloads

    for workload in discover_labeled_workloads(db):
        key = (
            str(workload.get("namespace") or "inference"),
            str(workload.get("name") or ""),
        )
        if not key[1] or key in managed:
            continue
        out.append(_workload_to_deploy_response(workload))
    return out


def find_labeled_workload(
    db: Session,
    name: str,
) -> Optional[Dict[str, Any]]:
    """Return the first Monitoring-discovered workload with this Deployment name."""
    from app.services.inference_monitoring_service import discover_labeled_workloads

    target = (name or "").strip()
    if not target:
        return None
    for workload in discover_labeled_workloads(db):
        if str(workload.get("name") or "") == target:
            return workload
    return None


def get_deployment(db: Session, name: str) -> Optional[models.InferenceDeployment]:
    """Get a single deployment by name."""
    return db.query(models.InferenceDeployment).filter(
        models.InferenceDeployment.name == name
    ).first()


def get_deployment_status(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Optional[dict]:
    """Get live deployment status from Kubernetes (DB-managed or labeled external)."""
    deployment = get_deployment(db, name)
    workload = None if deployment else find_labeled_workload(db, name)
    if not deployment and not workload:
        return None

    if deployment:
        namespace = deployment.namespace
        model_name = deployment.model_name
        model_source = deployment.model_source or "remote"
        target_node = deployment.target_node
        db_status = deployment.status or "unknown"
        api_endpoint = deployment.api_endpoint
        external_endpoint = deployment.external_endpoint
        gpu_resource = deployment.gpu_resource
        gpu_count = int(deployment.gpu_count or 0)
        db_replicas = int(deployment.replicas or 0)
        local_model_path = deployment.local_model_path
    else:
        assert workload is not None
        namespace = str(workload.get("namespace") or "inference")
        model_name = str(workload.get("name") or name)
        model_source = "cluster"
        target_node = workload.get("node_name")
        db_status = _health_to_status(str(workload.get("health") or ""))
        svc = str(workload.get("service_name") or name)
        port = int(workload.get("port") or 8000)
        api_endpoint = f"http://{svc}.{namespace}.svc:{port}"
        hostname = workload.get("external_hostname")
        external_endpoint = f"https://{hostname}" if hostname else None
        gpu_resource = workload.get("gpu_resource") or "nvidia.com/gpu"
        try:
            gpu_count = int(float(workload.get("gpu_count") or 0))
        except (TypeError, ValueError):
            gpu_count = 0
        db_replicas = int(workload.get("desired") or 0)
        local_model_path = None

    pods: List[Dict[str, Any]] = []

    def _append_pod_item(pod: Dict[str, Any]) -> None:
        pod_meta = pod.get("metadata", {}) or {}
        pod_status = pod.get("status", {}) or {}
        phase = pod_status.get("phase", "Unknown")
        container_statuses = pod_status.get("containerStatuses", []) or []
        ready_count = sum(1 for cs in container_statuses if cs.get("ready", False))
        total_count = len(container_statuses) or len(
            (pod.get("spec") or {}).get("containers") or []
        )
        restarts = sum(cs.get("restartCount", 0) for cs in container_statuses)
        not_ready_reason = None
        for cs in container_statuses:
            if cs.get("ready"):
                continue
            state = cs.get("state") or {}
            waiting = state.get("waiting") or {}
            if waiting.get("reason"):
                not_ready_reason = waiting.get("reason")
                break
            terminated = state.get("terminated") or {}
            if terminated.get("reason"):
                not_ready_reason = terminated.get("reason")
                break
        pods.append({
            "name": pod_meta.get("name", ""),
            "status": phase,
            "ready": f"{ready_count}/{total_count}",
            "restarts": restarts,
            "age": _calculate_age(pod_meta.get("creationTimestamp", "")),
            "namespace": namespace,
            "not_ready_reason": not_ready_reason,
        })

    # Platform deploys use ``app=<name>``; external YAML often uses
    # ``app.kubernetes.io/name`` only (e.g. bge-m3).
    for selector in (f"app={name}", f"app.kubernetes.io/name={name}"):
        ok, out = _run_kubectl(
            ["get", "pods", "-l", selector, "-n", namespace, "-o", "json"],
            cluster_api_url, cluster_token,
        )
        if ok and out.strip():
            try:
                items = json.loads(out).get("items", [])
                if items:
                    for pod in items:
                        _append_pod_item(pod)
                    break
            except (json.JSONDecodeError, KeyError) as e:
                logger.warning(f"Failed to parse pod info for {name}: {e}")

    # External YAML often uses different selectors; reuse discovery pods.
    if not pods and workload:
        from app.services.inference_monitoring_service import (
            _g,
            _meta,
            _pod_restarts,
            _status as _pod_status_obj,
        )
        for pod in workload.get("pods") or []:
            phase = str(_g(_pod_status_obj(pod), "phase") or "Unknown")
            container_statuses = _g(_pod_status_obj(pod), "containerStatuses") or []
            if not isinstance(container_statuses, list):
                container_statuses = []
            ready_count = sum(1 for cs in container_statuses if _g(cs, "ready"))
            total_count = len(container_statuses) or len(workload.get("containers") or [])
            not_ready_reason = None
            for cs in container_statuses:
                if _g(cs, "ready"):
                    continue
                state = _g(cs, "state") or {}
                waiting = _g(state, "waiting") or {}
                if _g(waiting, "reason"):
                    not_ready_reason = str(_g(waiting, "reason"))
                    break
            pods.append({
                "name": str(_g(_meta(pod), "name") or ""),
                "status": phase,
                "ready": f"{ready_count}/{total_count}",
                "restarts": int(_pod_restarts(pod)),
                "age": "",
                "namespace": namespace,
                "not_ready_reason": not_ready_reason,
            })

    # Labeled / pinned workloads may omit nvidia.com/gpu resources.
    if deployment is None and workload and gpu_count <= 0:
        from app.services.inference_monitoring_service import containers_indicate_gpu

        try:
            discovered = float(workload.get("gpu_count") or 0)
        except (TypeError, ValueError):
            discovered = 0.0
        if discovered > 0:
            gpu_count = int(discovered)
            if workload.get("gpu_resource"):
                gpu_resource = workload.get("gpu_resource")
        else:
            grez, gcnt = containers_indicate_gpu(workload.get("containers") or [])
            if gcnt and gcnt > 0:
                gpu_count = int(gcnt)
                if grez:
                    gpu_resource = grez

    dep_status = "Unknown"
    dep_message = ""
    desired_replicas = db_replicas
    current_replicas = 0
    ready_replicas = 0
    ok_dep, out_dep = _run_kubectl(
        ["get", "deployment", name, "-n", namespace, "-o", "json"],
        cluster_api_url, cluster_token,
    )
    if ok_dep and out_dep.strip():
        try:
            dep_data = json.loads(out_dep)
            dep_spec = dep_data.get("spec", {}) or {}
            dep_live_status = dep_data.get("status", {}) or {}
            desired_replicas = int(dep_spec.get("replicas", db_replicas or 0) or 0)
            current_replicas = int(dep_live_status.get("replicas", 0) or 0)
            ready_replicas = int(dep_live_status.get("readyReplicas", 0) or 0)
            conditions = dep_data.get("status", {}).get("conditions", [])
            for cond in conditions:
                if cond.get("type") == "Available":
                    dep_status = "Available" if cond.get("status") == "True" else "Unavailable"
                    dep_message = cond.get("message", "")
                    break
        except (json.JSONDecodeError, KeyError):
            pass
    elif workload:
        desired_replicas = int(workload.get("desired") or db_replicas or 0)
        ready_replicas = int(workload.get("ready") or 0)
        current_replicas = max(desired_replicas, ready_replicas)

    def _pod_ready(ready_value: str) -> bool:
        try:
            ready_count_str, total_count_str = str(ready_value).split("/", 1)
            ready_count = int(ready_count_str)
            total_count = int(total_count_str)
            return total_count > 0 and ready_count == total_count
        except Exception:
            return False

    # Container-level ready counts for the PODS summary (not Deployment readyReplicas).
    pod_ready_containers, pod_total_containers = pod_container_ready_counts(pods)

    not_ready_reason = next(
        (p.get("not_ready_reason") for p in pods if p.get("not_ready_reason")),
        None,
    )

    display_status = (db_status or "unknown").lower()
    if display_status == "deleting":
        display_status = "deleting"
    elif display_status == "failed":
        display_status = "failed"
    elif desired_replicas == 0 or (current_replicas == 0 and not pods):
        display_status = "stopped"
    else:
        has_running_ready_pod = any(
            (p.get("status", "").lower() == "running") and _pod_ready(p.get("ready", "0/0"))
            for p in pods
        )
        has_running_not_ready_pod = any(
            (p.get("status", "").lower() == "running") and not _pod_ready(p.get("ready", "0/0"))
            for p in pods
        )
        has_pending_pod = any(p.get("status", "").lower() == "pending" for p in pods)

        # Prefer container Ready over Deployment readyReplicas (those can disagree).
        if has_running_ready_pod:
            display_status = "running"
        elif has_running_not_ready_pod or has_pending_pod or dep_status == "Unavailable":
            display_status = "starting"
        else:
            display_status = "pending"

    if (
        deployment is not None
        and display_status == "running"
        and (deployment.status or "").lower() in ("deploying", "starting", "pending")
    ):
        deployment.status = "running"
        try:
            db.commit()
        except Exception:
            db.rollback()

    gpu_memory_used_mib: Optional[float] = None
    gpu_memory_total_mib: Optional[float] = None
    gpu_reserved_util: Optional[float] = None
    if deployment is not None:
        from app.services.deployment_profiles import parse_gpu_memory_utilization

        gpu_reserved_util = parse_gpu_memory_utilization(deployment.extra_args)
        if gpu_reserved_util is None and deployment.deployment_profile:
            from app.services.deployment_profiles import get_profile

            prof = get_profile(deployment.deployment_profile)
            if prof and prof.gpu_memory_utilization is not None:
                gpu_reserved_util = float(prof.gpu_memory_utilization)
    elif workload is not None:
        from app.services.deployment_profiles import parse_gpu_memory_utilization
        from app.services.inference_monitoring_service import _g

        for container in workload.get("containers") or []:
            parts: List[str] = []
            for field in ("args", "command"):
                raw = _g(container, field) or []
                if isinstance(raw, list):
                    parts.extend(str(p) for p in raw)
            joined = " ".join(parts)
            gpu_reserved_util = parse_gpu_memory_utilization(joined)
            if gpu_reserved_util is not None:
                break

    # Prefer cached monitoring snapshot (has used + total); fall back to sample used.
    try:
        from app.services import inference_monitoring_service as mon

        snap = getattr(mon, "_cached_snapshot", None)
        if snap is not None:
            for m in getattr(snap, "models", None) or []:
                if str(getattr(m, "name", "")) == name and str(
                    getattr(m, "namespace", "") or "inference"
                ) == namespace:
                    gpu_memory_used_mib = getattr(m, "gpu_memory_used_mib", None)
                    gpu_memory_total_mib = getattr(m, "gpu_memory_total_mib", None)
                    break
    except Exception:
        pass
    if gpu_memory_used_mib is None:
        try:
            sample = (
                db.query(models.InferenceMetricSample)
                .filter(
                    models.InferenceMetricSample.namespace == namespace,
                    models.InferenceMetricSample.name == name,
                )
                .order_by(models.InferenceMetricSample.sampled_at.desc())
                .first()
            )
            if sample is not None:
                gpu_memory_used_mib = sample.gpu_memory_used_mib
        except Exception:
            pass

    pinning = bool(deployment.gpu_pinning_enabled) if deployment else False
    gpu_device_index = deployment.gpu_device_index if deployment else None
    gpu_device_uuid = deployment.gpu_device_uuid if deployment else None

    return {
        "name": name,
        "status": db_status,
        "display_status": display_status,
        "namespace": namespace,
        "model_name": model_name,
        "model_source": model_source,
        "target_node": target_node,
        "local_model_path": local_model_path,
        "replicas": db_replicas,
        "desired_replicas": desired_replicas,
        "current_replicas": current_replicas,
        "ready_replicas": ready_replicas,
        "pod_ready_containers": pod_ready_containers,
        "pod_total_containers": pod_total_containers,
        "not_ready_reason": not_ready_reason,
        "gpu_resource": gpu_resource,
        "gpu_count": gpu_count,
        "gpu_pinning_enabled": pinning,
        "gpu_device_index": gpu_device_index,
        "gpu_device_uuid": gpu_device_uuid,
        "gpu_memory_used_mib": gpu_memory_used_mib,
        "gpu_memory_total_mib": gpu_memory_total_mib,
        "gpu_reserved_util": gpu_reserved_util,
        "api_endpoint": api_endpoint,
        "external_endpoint": external_endpoint,
        "pods": pods,
        "deployment_status": dep_status,
        "message": dep_message,
        "platform_managed": deployment is not None,
    }



def update_deployment(
    db: Session,
    name: str,
    request: schemas.InferenceUpdateRequest,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """Update an existing deployment (scale, change resources, etc.)."""
    deployment = get_deployment(db, name)
    if not deployment:
        return False, f"Deployment '{name}' not found"

    # Update DB fields
    if request.replicas is not None:
        deployment.replicas = request.replicas
    if request.gpu_resource is not None:
        deployment.gpu_resource = request.gpu_resource
    if request.gpu_count is not None:
        deployment.gpu_count = request.gpu_count
    if request.cpu_request is not None:
        deployment.cpu_request = request.cpu_request
    if request.cpu_limit is not None:
        deployment.cpu_limit = request.cpu_limit
    if request.memory_request is not None:
        deployment.memory_request = request.memory_request
    if request.memory_limit is not None:
        deployment.memory_limit = request.memory_limit
    if request.request_auth_token is not None:
        deployment.request_auth_token = request.request_auth_token or None
    if request.add_to_gateway is not None:
        deployment.add_to_gateway = request.add_to_gateway
    if request.context_window is not None:
        deployment.context_window = request.context_window
    if request.model_source is not None:
        deployment.model_source = request.model_source
    if request.target_node is not None:
        deployment.target_node = request.target_node
    if request.local_model_path is not None:
        deployment.local_model_path = request.local_model_path
    if request.hf_repo_id is not None:
        deployment.hf_repo_id = request.hf_repo_id or None
    if request.model_pvc_name is not None:
        deployment.model_pvc_name = request.model_pvc_name or None
    if request.extra_args is not None:
        deployment.extra_args = request.extra_args
    if request.env_vars is not None:
        deployment.env_vars = request.env_vars
    if request.vllm_image is not None:
        deployment.vllm_image = request.vllm_image
    if request.inference_runtime is not None:
        deployment.inference_runtime = request.inference_runtime.strip().lower()
    if request.inject_llama_context is not None:
        deployment.inject_llama_context = request.inject_llama_context
    if request.inject_llama_n_gpu_layers is not None:
        deployment.inject_llama_n_gpu_layers = request.inject_llama_n_gpu_layers
    if request.n_gpu_layers is not None:
        deployment.n_gpu_layers = request.n_gpu_layers
    if request.inject_max_model_len is not None:
        deployment.inject_max_model_len = request.inject_max_model_len
    if request.container_port is not None:
        deployment.container_port = request.container_port
    if request.service_port is not None:
        deployment.service_port = request.service_port

    # Keep token secret in sync if provided on update.
    if request.request_auth_token:
        secret_yaml = yaml.dump(_generate_secret_manifest(
            deployment.name, deployment.namespace, request.request_auth_token
        ))
        ok_secret, out_secret = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url, cluster_token,
            stdin_data=secret_yaml,
        )
        if not ok_secret:
            db.rollback()
            return False, f"Failed to update request auth secret: {out_secret}"
    elif request.request_auth_token == "":
        ok_secret, out_secret = _run_kubectl(
            ["delete", "secret", f"{deployment.name}-request-auth-token", "-n", deployment.namespace, "--ignore-not-found"],
            cluster_api_url, cluster_token,
        )
        if not ok_secret:
            db.rollback()
            return False, f"Failed to remove request auth secret: {out_secret}"

    rt = (deployment.inference_runtime or "vllm").lower()
    cp = int(deployment.container_port or 8000)
    sp = int(deployment.service_port or cp)
    deployment.api_endpoint = f"{deployment.name}.{deployment.namespace}.svc.cluster.local:{cp}"

    model_source = (deployment.model_source or "remote").strip().lower()
    remote_pvc_name_u: Optional[str] = None
    remote_mount_path_u: Optional[str] = None
    if rt != "whisper" and model_source not in ("local", "gallery"):
        remote_pvc_name_u, remote_mount_path_u, err_u = resolve_hf_remote_storage(
            deployment.model_name or "",
            deployment.hf_repo_id,
            deployment.model_pvc_name,
        )
        if err_u:
            db.rollback()
            return False, err_u

    # Re-generate and apply the deployment manifest
    if model_source == "gallery":
        from app.services import model_gallery_service as gallery_svc

        if not deployment.target_node or not deployment.local_model_path:
            db.rollback()
            return False, "Gallery deployment is missing target_node or local_model_path"

        use_shared = gallery_svc._shared_vllm_secret_exists(  # noqa: SLF001
            deployment.namespace, cluster_api_url, cluster_token,
        )
        per_deploy_secret: Optional[str] = None
        if deployment.request_auth_token and not use_shared:
            per_deploy_secret = f"{deployment.name}-request-auth-token"

        gpu_count = int(deployment.gpu_count or 0)
        deployment.vllm_image = gallery_svc.resolve_gallery_vllm_source_image(gpu_count, db=db)
        if settings.gallery_use_compat_image_tags:
            tag_ok, runtime_image, tag_msg = gallery_svc.ensure_compat_image_tag(
                cluster_api_url, cluster_token, deployment.target_node,
                deployment.model_name, deployment.namespace, gpu_count=gpu_count, db=db,
            )
            if tag_ok:
                deployment.vllm_image = runtime_image

        pinning = bool(deployment.gpu_pinning_enabled)
        dep_manifest = gallery_svc.generate_gallery_vllm_deployment(
            name=deployment.name,
            namespace=deployment.namespace,
            directory_name=deployment.model_name,
            host_path=deployment.local_model_path,
            target_node=deployment.target_node,
            replicas=deployment.replicas,
            gpu_resource=deployment.gpu_resource or "nvidia.com/gpu",
            gpu_count=int(deployment.gpu_count or 0),
            cpu_request=deployment.cpu_request or "2",
            cpu_limit=deployment.cpu_limit or "10",
            memory_request=deployment.memory_request or "6Gi",
            memory_limit=deployment.memory_limit or "20Gi",
            vllm_image=deployment.vllm_image,
            extra_args=deployment.extra_args,
            env_vars=deployment.env_vars,
            container_port=cp,
            use_shared_secret=use_shared,
            per_deploy_secret_name=per_deploy_secret,
            gpu_pinning_enabled=pinning,
            gpu_device_index=deployment.gpu_device_index if pinning else None,
            gpu_device_uuid=deployment.gpu_device_uuid if pinning else None,
            cdi_device=deployment.cdi_device if pinning else None,
            runtime_class_name=(
                deployment.runtime_class_name or "nvidia"
            ) if pinning else None,
        )
        dep_yaml = yaml.dump(dep_manifest)
    else:
        dep_yaml = yaml.dump(_generate_deployment_manifest(
            name=deployment.name,
            namespace=deployment.namespace,
            model_name=deployment.model_name,
            replicas=deployment.replicas,
            gpu_resource=deployment.gpu_resource or "nvidia.com/gpu",
            gpu_count=deployment.gpu_count,
            cpu_request=deployment.cpu_request or "2",
            cpu_limit=deployment.cpu_limit or "10",
            memory_request=deployment.memory_request or "6Gi",
            memory_limit=deployment.memory_limit or "20Gi",
            vllm_image=deployment.vllm_image,
            model_source=model_source,
            target_node=deployment.target_node,
            local_model_path=deployment.local_model_path,
            request_auth_token=deployment.request_auth_token,
            context_window=deployment.context_window,
            extra_args=deployment.extra_args,
            container_port=cp,
            health_path="/health",
            liveness_initial_delay_seconds=1800,
            liveness_period_seconds=30,
            liveness_failure_threshold=3,
            readiness_initial_delay_seconds=30,
            readiness_period_seconds=10,
            readiness_failure_threshold=3,
            shm_size_limit="4Gi",
            inference_runtime=rt,
            inject_llama_context=bool(deployment.inject_llama_context),
            inject_llama_n_gpu_layers=bool(deployment.inject_llama_n_gpu_layers),
            n_gpu_layers=deployment.n_gpu_layers,
            inject_max_model_len=bool(deployment.inject_max_model_len),
            remote_pvc_name=remote_pvc_name_u,
            remote_mount_path=remote_mount_path_u,
        ))

    _ = sp  # service may be patched separately if needed

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url, cluster_token,
        stdin_data=dep_yaml,
    )

    if ok:
        deployment.error_message = None
        deployment.status = "deploying"
        db.commit()
        return True, "Deployment updated successfully"
    else:
        db.rollback()
        return False, f"Failed to update deployment: {out}"


def delete_deployment(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """Delete a vLLM deployment and all associated K8s resources."""
    deployment = get_deployment(db, name)
    if not deployment:
        return False, f"Deployment '{name}' not found"

    namespace = deployment.namespace
    errors = []

    # Best-effort: drop the LiteLLM registration created by the deploy checkbox
    # or Actions → Add to Gateway. Do this before deleting the DB row.
    if deployment.add_to_gateway or litellm_client._is_litellm_installed(db):
        gw_ok, gw_msg = remove_model_from_gateway(db, name)
        if not gw_ok:
            errors.append(gw_msg)
        elif "No LiteLLM model" not in gw_msg and "skipped" not in gw_msg.lower():
            logger.info("delete_deployment %s: %s", name, gw_msg)

    # Delete K8s resources (best-effort)
    for resource, res_name in [
        ("deployment", name),
        ("service", name),
        ("pvc", f"{name}-model-cache"),
        ("secret", f"{name}-request-auth-token"),
        ("secret", f"{name}-hf-token"),  # cleanup for backward compatibility
        ("httproute", f"{name}-route"),
    ]:
        ok, out = _run_kubectl(
            ["delete", resource, res_name, "-n", namespace, "--ignore-not-found"],
            cluster_api_url, cluster_token,
        )
        if not ok:
            errors.append(f"Failed to delete {resource}/{res_name}: {out}")

    # Remove DB record
    db.delete(deployment)
    db.commit()

    if errors:
        return True, f"Deployment deleted with warnings: {'; '.join(errors)}"
    return True, "Deployment deleted successfully"


def restart_deployment(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """Perform a rolling restart of the deployment."""
    deployment = get_deployment(db, name)
    namespace: Optional[str] = None
    if deployment:
        namespace = deployment.namespace
    else:
        workload = find_labeled_workload(db, name)
        if workload:
            namespace = str(workload.get("namespace") or "inference")
    if not namespace:
        return False, f"Deployment '{name}' not found"

    ok, out = _run_kubectl(
        ["rollout", "restart", f"deployment/{name}", "-n", namespace],
        cluster_api_url, cluster_token,
    )

    if ok:
        return True, f"Rolling restart initiated for {name}"
    return False, f"Failed to restart: {out}"


def stop_deployment(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """Stop an inference deployment by scaling replicas to zero."""
    deployment = get_deployment(db, name)
    if not deployment:
        return False, (
            f"Deployment '{name}' is not platform-managed; "
            "scale or stop it with kubectl, or redeploy via the UI"
        )

    ok, out = _run_kubectl(
        ["scale", "deployment", name, "-n", deployment.namespace, "--replicas=0"],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, f"Failed to stop deployment: {out}"

    deployment.replicas = 0
    deployment.status = "stopped"
    db.commit()
    return True, f"Deployment '{name}' scaled to 0 (stopped)"


def get_pod_logs(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
    pod_name: Optional[str] = None,
    tail_lines: int = 500,
) -> Tuple[bool, str]:
    """Get logs from serving pod(s), with fallbacks when the container never started."""
    deployment = get_deployment(db, name)
    namespace: Optional[str] = None
    if deployment:
        namespace = deployment.namespace
    else:
        workload = find_labeled_workload(db, name)
        if workload:
            namespace = str(workload.get("namespace") or "inference")
    if not namespace:
        return False, f"Deployment '{name}' not found"

    if pod_name is not None:
        pod_name = pod_name.strip() or None
    if pod_name and not _is_valid_k8s_name(pod_name):
        # Reject flag-looking values ("--server=…") before they reach kubectl
        # as a positional; cobra accepts interspersed flags.
        return False, "Invalid pod_name"

    def _try_logs(
        target_pod: str,
        *,
        previous: bool = False,
        container: Optional[str] = "vllm",
    ) -> Tuple[bool, str]:
        cmd = ["logs", target_pod, "-n", namespace, f"--tail={tail_lines}"]
        if container:
            cmd.extend(["-c", container])
        if previous:
            cmd.append("--previous")
        return _run_kubectl(cmd, cluster_api_url, cluster_token)

    if not pod_name:
        ok_pods, pods_out = _run_kubectl(
            ["get", "pods", "-n", namespace, "-l", f"app={name}",
             "--sort-by=.metadata.creationTimestamp",
             "-o", "jsonpath={.items[-1].metadata.name}"],
            cluster_api_url, cluster_token,
        )
        pod_name = (pods_out or "").strip() if ok_pods else ""
        if not pod_name:
            workload = find_labeled_workload(db, name) if not deployment else None
            if workload and workload.get("pods"):
                from app.services.inference_monitoring_service import _g, _meta
                pod_name = str(_g(_meta(workload["pods"][-1]), "name") or "") or None

    if pod_name:
        for container in ("vllm", None):
            for previous in (False, True):
                ok, out = _try_logs(pod_name, previous=previous, container=container)
                if ok and (out or "").strip():
                    return True, out

        ok_desc, desc = _run_kubectl(
            ["describe", "pod", pod_name, "-n", namespace],
            cluster_api_url, cluster_token,
        )
        if ok_desc:
            lines = []
            in_events = False
            for line in (desc or "").splitlines():
                if line.startswith("Events:"):
                    in_events = True
                if in_events:
                    lines.append(line)
                elif line.startswith("Status:") or line.startswith("Reason:") or line.startswith("Message:"):
                    lines.append(line)
            event_block = "\n".join(lines).strip()
            hint = (
                f"No logs from pod '{pod_name}' "
                "(container did not start or already exited).\n\n"
            )
            if event_block:
                return True, hint + "Pod diagnostics:\n" + event_block
            return True, hint + (desc or "No pod diagnostics available.")

    for container in ("vllm", None):
        cmd = ["logs", "-l", f"app={name}", "-n", namespace, f"--tail={tail_lines}"]
        if container:
            cmd.extend(["-c", container])
        ok, out = _run_kubectl(cmd, cluster_api_url, cluster_token)
        if ok and (out or "").strip():
            return True, out
        ok_prev, out_prev = _run_kubectl(cmd + ["--previous"], cluster_api_url, cluster_token)
        if ok_prev and (out_prev or "").strip():
            return True, out_prev

    return False, f"No logs available for deployment '{name}'"


def resolve_external_hostname(
    deploy_name: str,
    cluster_api_url: str,
    cluster_token: str,
    override: Optional[str] = None,
    gateway_name: str = "weaverai-gateway-fabric",
    gateway_namespace: str = "platform",
) -> str:
    """Resolve the HTTPRoute hostname for an inference deployment."""
    hostname = (override or "").strip()
    if hostname:
        return hostname
    hostname = f"{deploy_name}.inference.local"
    ok, out = _run_kubectl(
        ["get", "gateway", gateway_name, "-n", gateway_namespace, "-o", "json"],
        cluster_api_url, cluster_token,
    )
    if ok and out.strip():
        try:
            gw_data = json.loads(out)
            addresses = gw_data.get("status", {}).get("addresses", [])
            if addresses:
                gw_addr = addresses[0].get("value", "")
                if gw_addr:
                    hostname = f"{deploy_name}.{gw_addr}.nip.io"
        except (json.JSONDecodeError, KeyError, IndexError):
            pass
    return hostname


def create_httproute(
    db: Session,
    name: str,
    cluster_api_url: str,
    cluster_token: str,
    gateway_name: str = "weaverai-gateway-fabric",
    gateway_namespace: str = "platform",
    hostname: Optional[str] = None,
) -> Tuple[bool, str]:
    """Create an HTTPRoute for external access to the vLLM API."""
    deployment = get_deployment(db, name)
    if not deployment:
        return False, f"Deployment '{name}' not found"

    resolved_hostname = resolve_external_hostname(
        name, cluster_api_url, cluster_token,
        override=hostname,
        gateway_name=gateway_name,
        gateway_namespace=gateway_namespace,
    )

    bp = int(deployment.container_port or 8000)
    route_yaml = yaml.dump(_generate_httproute_manifest(
        name, deployment.namespace, resolved_hostname, gateway_name, gateway_namespace, backend_port=bp
    ))

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url, cluster_token,
        stdin_data=route_yaml,
    )

    if ok:
        deployment.external_endpoint = resolved_hostname
        if _is_httproute_crd_missing(deployment.error_message or ""):
            deployment.error_message = None
        db.commit()
        return True, f"HTTPRoute created. External endpoint: {resolved_hostname}"
    if _is_httproute_crd_missing(out):
        return False, (
            "Gateway API HTTPRoute CRDs are not installed on this cluster. "
            "Install Envoy Gateway (or another Gateway API provider) first, "
            "or use the internal ClusterIP endpoint."
        )
    return False, f"Failed to create HTTPRoute: {out}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _calculate_age(creation_timestamp: str) -> str:
    """Convert ISO timestamp to a human-readable age string."""
    if not creation_timestamp:
        return "Unknown"
    try:
        # K8s timestamps: 2024-01-01T00:00:00Z
        created = datetime.fromisoformat(creation_timestamp.replace("Z", "+00:00"))
        now = datetime.now(created.tzinfo)
        delta = now - created
        seconds = int(delta.total_seconds())

        if seconds < 60:
            return f"{seconds}s"
        minutes = seconds // 60
        if minutes < 60:
            return f"{minutes}m"
        hours = minutes // 60
        if hours < 24:
            return f"{hours}h"
        days = hours // 24
        return f"{days}d"
    except Exception:
        return "Unknown"


def add_model_to_gateway(db: Session, name: str) -> Tuple[bool, str, Optional[dict]]:
    """
    Register an inference deployment in LiteLLM model registry.
    Returns (success, message, gateway_response).
    """
    deployment = get_deployment(db, name)
    if not deployment:
        return False, f"Deployment '{name}' not found", None

    master_key = litellm_client.get_gateway_master_key(db)
    if not master_key:
        return False, "LiteLLM master key is missing in gateway values.yaml", None

    gateway_base_url = litellm_client.get_gateway_base_url(db)
    # The URL addresses the Service, so it must use service_port. These default to the
    # same value, which hid the mismatch until someone changed Service Port in the form.
    port = int(deployment.service_port or deployment.container_port or 8000)
    model_api_base = f"http://{deployment.name}.{deployment.namespace}.svc.cluster.local:{port}"

    rt = (deployment.inference_runtime or "vllm").lower()
    if rt == "llama_cpp":
        litellm_params: Dict[str, Any] = {
            "model": deployment.name,
            "custom_llm_provider": "openai",
            "litellm_credential_name": None,
            "api_base": model_api_base,
        }
    elif rt == "whisper":
        litellm_params = {
            "model": deployment.model_name,
            "custom_llm_provider": "openai",
            "litellm_credential_name": None,
            # LiteLLM hands api_base to the OpenAI SDK as base_url and the SDK appends
            # "/audio/transcriptions"; speaches serves that under /v1. Without the
            # suffix a perfectly healthy pod answers every gateway call with a 404.
            "api_base": f"{model_api_base}/v1",
        }
    else:
        litellm_params = {
            "model": deployment.model_name,
            "custom_llm_provider": "hosted_vllm",
            "litellm_credential_name": None,
            "api_base": model_api_base,
        }

    payload: Dict[str, Any] = {
        "model_name": deployment.name,
        "litellm_params": litellm_params,
        "model_info": {"mode": "audio_transcription"} if rt == "whisper" else {},
    }
    if deployment.request_auth_token:
        payload["litellm_params"]["api_key"] = deployment.request_auth_token

    try:
        response = requests.post(
            f"{gateway_base_url}/model/new",
            json=payload,
            headers={
                "Authorization": f"Bearer {master_key}",
                "Content-Type": "application/json",
                "Accept": "*/*",
            },
            timeout=30,
        )
    except requests.RequestException as e:
        return False, f"Failed to reach LiteLLM gateway API: {str(e)}", None

    if response.status_code >= 400:
        detail = response.text.strip() or f"HTTP {response.status_code}"
        return False, f"LiteLLM rejected model registration: {detail}", None

    try:
        data = response.json()
    except ValueError:
        data = {"raw": response.text}

    if not deployment.add_to_gateway:
        deployment.add_to_gateway = True
        try:
            db.commit()
        except Exception:
            db.rollback()

    return True, f"Model '{deployment.name}' added to gateway", data


def remove_model_from_gateway(db: Session, name: str) -> Tuple[bool, str]:
    """Unregister ``name`` from LiteLLM (``POST /model/delete``).

    Looks up matching ``model_name`` entries via ``GET /model/info``, then
    deletes by LiteLLM model id. Missing gateway / missing model is treated
    as success so deployment delete is not blocked.
    """
    if not litellm_client._is_litellm_installed(db):
        return True, "LiteLLM not installed; skipped gateway unregister"

    master_key = litellm_client.get_gateway_master_key(db)
    if not master_key:
        return True, "LiteLLM master key missing; skipped gateway unregister"

    gateway_base_url = litellm_client.get_gateway_base_url(db)
    headers = {
        "Authorization": f"Bearer {master_key}",
        "Content-Type": "application/json",
        "Accept": "*/*",
    }

    try:
        info_resp = requests.get(
            f"{gateway_base_url}/model/info",
            headers=headers,
            timeout=30,
        )
    except requests.RequestException as e:
        return False, f"Failed to reach LiteLLM gateway API: {e}"

    if info_resp.status_code >= 400:
        detail = info_resp.text.strip() or f"HTTP {info_resp.status_code}"
        return False, f"LiteLLM model list failed: {detail}"

    try:
        payload = info_resp.json()
    except ValueError:
        return False, "LiteLLM model list returned non-JSON"

    entries = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        entries = []

    model_ids: List[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("model_name") or "") != name:
            continue
        info = entry.get("model_info") if isinstance(entry.get("model_info"), dict) else {}
        mid = info.get("id") or entry.get("model_id") or entry.get("id")
        if mid:
            model_ids.append(str(mid))

    if not model_ids:
        return True, f"No LiteLLM model named '{name}' to remove"

    deleted = 0
    errors: List[str] = []
    for mid in model_ids:
        try:
            del_resp = requests.post(
                f"{gateway_base_url}/model/delete",
                json={"id": mid},
                headers=headers,
                timeout=30,
            )
        except requests.RequestException as e:
            errors.append(f"id={mid}: {e}")
            continue
        if del_resp.status_code >= 400:
            detail = del_resp.text.strip() or f"HTTP {del_resp.status_code}"
            # Already gone is fine.
            if del_resp.status_code in (404, 400) and "not found" in detail.lower():
                continue
            errors.append(f"id={mid}: {detail}")
            continue
        deleted += 1

    if errors and deleted == 0:
        return False, f"Failed to unregister '{name}' from LiteLLM: {'; '.join(errors)}"
    if errors:
        return True, (
            f"Unregistered {deleted} LiteLLM entr(y/ies) for '{name}' "
            f"with warnings: {'; '.join(errors)}"
        )
    return True, f"Unregistered {deleted} LiteLLM entr(y/ies) for '{name}'"


GPU_RESOURCE_PREFIXES = ("nvidia.com/gpu", "nvidia.com/mig-", "amd.com/gpu")


def _is_gpu_resource_key(key: str) -> bool:
    return any(key.startswith(prefix) or key == prefix for prefix in GPU_RESOURCE_PREFIXES)


def _parse_int_resource(value: Any) -> int:
    if value is None:
        return 0
    text = str(value).strip()
    if not text or text == "0":
        return 0
    try:
        # Kubernetes extended resources are whole numbers; MIG may use "1".
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _gpu_requests_from_pod(pod: dict) -> Dict[str, int]:
    """Sum GPU resource requests for a pod (running + pending scheduled pods)."""
    totals: Dict[str, int] = {}
    phase = (pod.get("status") or {}).get("phase") or ""
    if phase in ("Failed", "Succeeded"):
        return totals
    spec = pod.get("spec") or {}
    for container in spec.get("containers") or []:
        requests = (container.get("resources") or {}).get("requests") or {}
        for key, raw in requests.items():
            if _is_gpu_resource_key(key):
                totals[key] = totals.get(key, 0) + _parse_int_resource(raw)
    for container in spec.get("initContainers") or []:
        requests = (container.get("resources") or {}).get("requests") or {}
        for key, raw in requests.items():
            if _is_gpu_resource_key(key):
                totals[key] = totals.get(key, 0) + _parse_int_resource(raw)
    return totals


def get_node_gpu_capacity(
    cluster_api_url: str,
    cluster_token: str,
    node: Optional[str] = None,
) -> Tuple[bool, Any]:
    """Per-node GPU allocatable, allocated, and free counts."""
    ok_nodes, out_nodes = _run_kubectl(
        ["get", "nodes", "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_nodes:
        return False, f"Failed to list cluster nodes: {out_nodes}"

    ok_pods, out_pods = _run_kubectl(
        ["get", "pods", "-A", "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_pods:
        return False, f"Failed to list cluster pods: {out_pods}"

    try:
        node_data = json.loads(out_nodes or "{}")
        pod_data = json.loads(out_pods or "{}")
    except json.JSONDecodeError as exc:
        return False, f"Failed to parse cluster data: {exc}"

    allocated_by_node: Dict[str, Dict[str, int]] = {}
    for pod in pod_data.get("items") or []:
        pod_node = (pod.get("spec") or {}).get("nodeName") or ""
        if not pod_node:
            continue
        pod_gpus = _gpu_requests_from_pod(pod)
        if not pod_gpus:
            continue
        node_alloc = allocated_by_node.setdefault(pod_node, {})
        for resource, count in pod_gpus.items():
            node_alloc[resource] = node_alloc.get(resource, 0) + count

    nodes_out: List[Dict[str, Any]] = []
    for item in node_data.get("items") or []:
        name = (item.get("metadata") or {}).get("name") or ""
        if not name:
            continue
        if node and name != node:
            continue
        allocatable = (item.get("status") or {}).get("allocatable") or {}
        resources: List[Dict[str, int]] = []
        for key, raw in allocatable.items():
            if not _is_gpu_resource_key(key):
                continue
            alloc = _parse_int_resource(raw)
            if alloc <= 0:
                continue
            used = allocated_by_node.get(name, {}).get(key, 0)
            free = max(alloc - used, 0)
            resources.append({
                "resource": key,
                "allocatable": alloc,
                "allocated": used,
                "free": free,
            })
        resources.sort(key=lambda r: r["resource"])
        nodes_out.append({
            "node": name,
            "has_gpu": len(resources) > 0,
            "resources": resources,
        })

    nodes_out.sort(key=lambda n: n["node"])
    if node and not nodes_out:
        return False, f"Node '{node}' not found"
    return True, {"nodes": nodes_out}


def get_model_source_nodes(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Any]:
    ok_nodes, out_nodes = _run_kubectl(
        ["get", "nodes", "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_nodes:
        return False, f"Failed to list cluster nodes: {out_nodes}"
    try:
        node_data = json.loads(out_nodes or "{}")
        all_nodes = [item.get("metadata", {}).get("name", "") for item in node_data.get("items", [])]
        all_nodes = [n for n in all_nodes if n]
    except Exception as exc:
        return False, f"Failed to parse cluster nodes: {exc}"

    gpu_nodes: List[str] = []
    for node in node_data.get("items", []):
        name = node.get("metadata", {}).get("name", "")
        alloc = node.get("status", {}).get("allocatable", {}) or {}
        has_gpu = any(key.startswith("nvidia.com/") or key.startswith("amd.com/") for key in alloc.keys())
        if has_gpu and name:
            gpu_nodes.append(name)

    # Fallback to all nodes when no GPU nodes are currently allocatable.
    no_gpu_fallback = len(gpu_nodes) == 0
    return True, {
        "gpu_nodes": gpu_nodes,
        "all_nodes": all_nodes,
        "no_gpu_fallback": no_gpu_fallback,
    }


def _validate_local_model_host_path(
    *,
    name: str,
    namespace: str,
    target_node: str,
    host_path: str,
    cluster_api_url: str,
    cluster_token: str,
    expected_subpath: Optional[str] = None,
) -> Tuple[bool, str]:
    checker_name = _safe_checker_pod_name(name)
    check_target = f"/host-model/{expected_subpath}" if expected_subpath else "/host-model"
    checker_manifest = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": checker_name, "namespace": namespace},
        "spec": {
            "restartPolicy": "Never",
            "nodeName": target_node,
            "containers": [{
                "name": "checker",
                "image": settings.inference_preflight_image,
                "command": ["/bin/sh", "-c", 'test -d "$1" && test -r "$1"', "sh", check_target],
                "volumeMounts": [{"name": "model-host-path", "mountPath": "/host-model", "readOnly": True}],
            }],
            "volumes": [{
                "name": "model-host-path",
                "hostPath": {"path": host_path, "type": "Directory"},
            }],
        },
    }
    try:
        ok_apply, out_apply = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url,
            cluster_token,
            stdin_data=yaml.dump(checker_manifest),
        )
        if not ok_apply:
            return False, f"Failed to run local path preflight on node '{target_node}': {out_apply}"

        ok_wait, out_wait = _run_kubectl(
            ["wait", "--for=condition=Ready", f"pod/{checker_name}", "-n", namespace, "--timeout=45s"],
            cluster_api_url,
            cluster_token,
        )
        if not ok_wait:
            # Container can exit very fast before reaching Ready; inspect phase directly.
            ok_phase, out_phase = _run_kubectl(
                ["get", "pod", checker_name, "-n", namespace, "-o", "jsonpath={.status.phase}"],
                cluster_api_url,
                cluster_token,
            )
            if not ok_phase or out_phase.strip() != "Succeeded":
                # A checker pod that never started tells us nothing about the path. Report
                # that separately: air-gapped nodes cannot pull the default Docker Hub
                # busybox ref, and blaming the path there sends people to debug a
                # directory that is perfectly fine (see inference_preflight_image).
                _, out_waiting = _run_kubectl(
                    [
                        "get", "pod", checker_name, "-n", namespace, "-o",
                        "jsonpath={.status.containerStatuses[0].state.waiting.reason}",
                    ],
                    cluster_api_url,
                    cluster_token,
                )
                waiting_reason = out_waiting.strip()
                if "ImagePull" in waiting_reason or "ErrImage" in waiting_reason:
                    return False, (
                        f"Local path preflight could not start on node '{target_node}': the checker "
                        f"image '{settings.inference_preflight_image}' could not be pulled "
                        f"({waiting_reason}). This says nothing about the model path. On an "
                        f"air-gapped cluster, set INFERENCE_PREFLIGHT_IMAGE to a locally available "
                        f"image, e.g. weaverai-registry.local/busybox:1.36."
                    )
                if expected_subpath:
                    return False, (
                        f"Model path '{host_path}' does not contain expected cache dir "
                        f"'{expected_subpath}' on node '{target_node}'."
                    )
                return False, f"Model path does not exist on selected node: {host_path}."
        return True, f"Validated host path '{host_path}' on node '{target_node}'"
    finally:
        _run_kubectl(
            ["delete", "pod", checker_name, "-n", namespace, "--ignore-not-found"],
            cluster_api_url,
            cluster_token,
        )
