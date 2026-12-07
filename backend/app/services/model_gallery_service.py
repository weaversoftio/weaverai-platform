"""Model Gallery: discover staged weights on GPU nodes and build Gallery vLLM manifests."""
from __future__ import annotations

import json
import logging
import re
import shlex
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import yaml
from sqlalchemy.orm import Session

from app.config import settings
from app.services.kubectl_runner import run_kubectl as _run_kubectl
from app.services.model_gallery_names import (
    gallery_model_host_path,
    validate_gallery_model_name,
)

logger = logging.getLogger(__name__)

LABEL_GALLERY_JOB = "weaverai.io/gallery-job"
GALLERY_JOB_SCAN = "gallery-scan"
GALLERY_JOB_VLLM_CHECK = "gallery-vllm-check"
GALLERY_JOB_CTR_TAG = "gallery-ctr-tag"
GALLERY_JOB_DELETE = "gallery-delete"

WEIGHT_FILE_NAMES = frozenset({
    "pytorch_model.bin",
    "model.safetensors",
    "model.bin",
    "consolidated.safetensors",
})

_SCANNER_PYTHON = r'''
import json, os, sys, shutil
BASE = os.environ.get("GALLERY_BASE", "/srv/weaver/models")
SKIP = {".imports"}
WEIGHT_NAMES = {"pytorch_model.bin", "model.bin", "model.safetensors", "consolidated.safetensors"}
SIDECAR = ".weaverai-gallery.json"

def estimate_params(config):
    for key in ("num_parameters", "n_params", "n_parameters"):
        raw = config.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            return int(raw)
    hidden = config.get("hidden_size") or config.get("d_model")
    layers = config.get("num_hidden_layers") or config.get("n_layer") or config.get("num_layers")
    vocab = config.get("vocab_size")
    intermediate = config.get("intermediate_size") or config.get("ffn_dim")
    try:
        if hidden and layers and vocab:
            h = int(hidden)
            l = int(layers)
            v = int(vocab)
            i = int(intermediate) if intermediate else 4 * h
            return v * h + l * (4 * h * h + 2 * h * i)
    except (TypeError, ValueError):
        return None
    return None

def metadata_from_config(path, size_bytes):
    cfg_path = os.path.join(path, "config.json")
    meta = {
        "model_type": None, "architectures": [], "hidden_size": None,
        "num_hidden_layers": None, "max_position_embeddings": None,
        "torch_dtype": None, "weight_bytes": int(size_bytes or 0),
        "estimated_params": None,
    }
    if not os.path.isfile(cfg_path):
        return meta
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            config = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return meta
    if not isinstance(config, dict):
        return meta
    meta["model_type"] = config.get("model_type")
    arch = config.get("architectures") or []
    if isinstance(arch, str):
        arch = [arch]
    if isinstance(arch, list):
        meta["architectures"] = [str(a) for a in arch]
    for key in ("hidden_size", "num_hidden_layers", "max_position_embeddings"):
        raw = config.get(key)
        if isinstance(raw, (int, float)):
            meta[key] = int(raw)
    dtype = config.get("torch_dtype") or config.get("dtype")
    if dtype is not None:
        meta["torch_dtype"] = str(dtype)
    meta["estimated_params"] = estimate_params(config)
    return meta

def metadata_incomplete(meta):
    if not isinstance(meta, dict):
        return True
    return not (
        meta.get("model_type")
        or meta.get("architectures")
        or meta.get("max_position_embeddings")
        or meta.get("estimated_params")
    )

results = []
disk_total = disk_free = None
try:
    usage = shutil.disk_usage(BASE if os.path.isdir(BASE) else os.path.dirname(BASE) or "/")
    disk_total = int(usage.total)
    disk_free = int(usage.free)
except OSError:
    pass
if not os.path.isdir(BASE):
    print(json.dumps({
        "models": [], "error": f"gallery base missing: {BASE}",
        "disk_total_bytes": disk_total, "disk_free_bytes": disk_free,
    }))
    sys.exit(0)
for entry in sorted(os.listdir(BASE)):
    if entry.startswith(".") or entry in SKIP:
        continue
    path = os.path.join(BASE, entry)
    if not os.path.isdir(path):
        continue
    has_config = os.path.isfile(os.path.join(path, "config.json"))
    weight_files = []
    size_bytes = 0
    try:
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if name.startswith("."):
                    continue
                fp = os.path.join(dirpath, name)
                if os.path.isfile(fp):
                    if name.endswith(".safetensors") or name in WEIGHT_NAMES:
                        rel = os.path.relpath(fp, path).replace("\\", "/")
                        weight_files.append(rel)
                    try:
                        size_bytes += os.path.getsize(fp)
                    except OSError:
                        pass
    except OSError as exc:
        results.append({
            "name": entry, "directory_name": entry,
            "host_path": path, "has_config": has_config, "has_weights": False,
            "weight_files": [], "size_bytes": 0, "valid": False,
            "validation_errors": [str(exc)],
            "verification": {"status": "rejected", "errors": [str(exc)], "warnings": []},
            "metadata": None,
        })
        continue
    sidecar = None
    sidecar_path = os.path.join(path, SIDECAR)
    if os.path.isfile(sidecar_path):
        try:
            with open(sidecar_path, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict):
                sidecar = parsed
        except (OSError, ValueError):
            sidecar = None
    has_weights = len(weight_files) > 0
    errors = []
    if not has_config:
        errors.append("missing config.json")
    if not has_weights:
        errors.append("missing model weight files")
    verification = None
    metadata = None
    if sidecar:
        verification = {
            "status": sidecar.get("status") or ("rejected" if sidecar.get("errors") else "verified"),
            "errors": sidecar.get("errors") or [],
            "warnings": sidecar.get("warnings") or [],
        }
        metadata = sidecar.get("metadata")
        errors = list(verification["errors"] or errors)
        if sidecar.get("weight_files"):
            weight_files = list(sidecar["weight_files"])
            has_weights = len(weight_files) > 0
    else:
        status = "rejected" if errors else "verified"
        verification = {"status": status, "errors": errors, "warnings": []}
    if metadata_incomplete(metadata) and has_config:
        metadata = metadata_from_config(path, size_bytes)
    valid = verification["status"] in ("verified", "verified_with_warnings") and has_config and has_weights
    results.append({
        "name": entry,
        "directory_name": entry,
        "host_path": path,
        "has_config": has_config,
        "has_weights": has_weights,
        "weight_files": sorted(weight_files),
        "size_bytes": size_bytes,
        "valid": valid,
        "validation_errors": errors,
        "verification": verification,
        "metadata": metadata,
    })
print(json.dumps({
    "models": results,
    "disk_total_bytes": disk_total,
    "disk_free_bytes": disk_free,
}))
'''

_DELETE_PYTHON = r'''
import json, os, shutil, sys
base = os.environ.get("GALLERY_BASE", "/srv/weaver/models")
name = os.environ.get("MODEL_NAME", "")
if not name or name.startswith(".") or name in {".imports", "imports"}:
    print(json.dumps({"error": "invalid model name"}))
    sys.exit(1)
target = os.path.join(base, name)
try:
    real_base = os.path.realpath(base)
    real_target = os.path.realpath(target)
except OSError as exc:
    print(json.dumps({"error": str(exc)}))
    sys.exit(1)
prefix = real_base if real_base.endswith(os.sep) else real_base + os.sep
if not real_target.startswith(prefix):
    print(json.dumps({"error": "path escape blocked"}))
    sys.exit(1)
if not os.path.isdir(real_target):
    print(json.dumps({"error": "model directory not found", "path": real_target}))
    sys.exit(2)
shutil.rmtree(real_target)
print(json.dumps({"deleted": True, "path": real_target}))
'''

_VLLM_CHECK_SHELL = r'''
set +e
CTR="ctr --address /run/containerd/containerd.sock"
if $CTR -n k8s.io images ls name 2>/dev/null | grep -F "$CHECK_IMAGE" >/dev/null; then
  printf '{"present":true,"image":"%s"}\n' "$CHECK_IMAGE"
else
  printf '{"present":false,"image":"%s"}\n' "$CHECK_IMAGE"
fi
'''

_CTR_TAG_SHELL = r'''
set -e
CTR="ctr --address /run/containerd/containerd.sock"
if $CTR -n k8s.io images ls name 2>/dev/null | grep -F "$TARGET_IMAGE" >/dev/null; then
  echo '{"tagged":true,"message":"target already present"}'
  exit 0
fi
if ! $CTR -n k8s.io images ls name 2>/dev/null | grep -F "$SOURCE_IMAGE" >/dev/null; then
  echo "{\"tagged\":false,\"error\":\"source image not found: $SOURCE_IMAGE\"}"
  exit 1
fi
$CTR -n k8s.io images tag "$SOURCE_IMAGE" "$TARGET_IMAGE"
echo '{"tagged":true,"message":"tagged successfully"}'
'''


def _gallery_base_path() -> str:
    return (settings.gallery_models_base_path or "/srv/weaver/models").rstrip("/")


def _resolve_default_node(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
    node: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    target = (node or "").strip()
    if target:
        return target, None
    from app.services.inference_service import get_model_source_nodes

    ok, data = get_model_source_nodes(db, cluster_api_url, cluster_token)
    if not ok:
        return None, str(data)
    gpu_nodes = list(data.get("gpu_nodes") or [])
    all_nodes = list(data.get("all_nodes") or [])
    fallback = bool(data.get("no_gpu_fallback"))
    chosen = gpu_nodes if not fallback else all_nodes
    if not chosen:
        return None, "No cluster nodes available for gallery scan"
    return str(chosen[0]), None


def _job_name(prefix: str) -> str:
    safe = re.sub(r"[^a-z0-9-]", "-", prefix.lower())[:40].strip("-") or "gallery"
    return f"{safe}-{int(time.time())}"[:63]


def _run_node_job(
    *,
    job_name: str,
    namespace: str,
    target_node: str,
    job_kind: str,
    image: str,
    command: List[str],
    args: List[str],
    env: List[Dict[str, str]],
    mounts: List[Dict[str, Any]],
    privileged: bool,
    cluster_api_url: str,
    cluster_token: str,
    timeout_seconds: int,
    mount_containerd_socket: bool = False,
    runtime_class_name: Optional[str] = None,
    image_pull_policy: Optional[str] = None,
) -> Tuple[bool, str]:
    volume_mounts: List[Dict[str, Any]] = []
    volumes: List[Dict[str, Any]] = []
    for idx, m in enumerate(mounts):
        vol_name = m.get("name") or f"vol-{idx}"
        host_path = m["hostPath"]
        mount_path = m.get("mountPath") or host_path
        read_only = bool(m.get("readOnly", True))
        volume_mounts.append({
            "name": vol_name,
            "mountPath": mount_path,
            "readOnly": read_only,
        })
        hp_type = m.get("hostPathType") or ("Directory" if read_only else "DirectoryOrCreate")
        volumes.append({
            "name": vol_name,
            "hostPath": {"path": host_path, "type": hp_type},
        })
    if mount_containerd_socket:
        volume_mounts.append({
            "name": "containerd-sock",
            "mountPath": "/run/containerd/containerd.sock",
        })
        volumes.append({
            "name": "containerd-sock",
            "hostPath": {"path": "/run/containerd/containerd.sock", "type": "Socket"},
        })

    container: Dict[str, Any] = {
        "name": "worker",
        "image": image,
        "command": command,
        "args": args,
        "env": env,
        "volumeMounts": volume_mounts,
    }
    if image_pull_policy:
        container["imagePullPolicy"] = image_pull_policy
    if privileged:
        container["securityContext"] = {"privileged": True}

    manifest: Dict[str, Any] = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": job_name,
            "namespace": namespace,
            "labels": {
                LABEL_GALLERY_JOB: job_kind,
            },
        },
        "spec": {
            "ttlSecondsAfterFinished": 300,
            "backoffLimit": 0,
            "activeDeadlineSeconds": timeout_seconds,
            "template": {
                "metadata": {"labels": {LABEL_GALLERY_JOB: job_kind}},
                "spec": {
                    "restartPolicy": "Never",
                    "nodeName": target_node,
                    "containers": [container],
                    "volumes": volumes,
                },
            },
        },
    }
    if runtime_class_name:
        manifest["spec"]["template"]["spec"]["runtimeClassName"] = runtime_class_name
    ok_apply, out_apply = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=yaml.dump(manifest),
    )
    if not ok_apply:
        return False, out_apply or "failed to create gallery job"

    ok_wait, out_wait = _run_kubectl(
        [
            "wait", "--for=condition=complete",
            f"job/{job_name}", "-n", namespace,
            f"--timeout={timeout_seconds}s",
        ],
        cluster_api_url,
        cluster_token,
        timeout=timeout_seconds + 30,
    )
    ok_logs, logs = _run_kubectl(
        ["logs", f"job/{job_name}", "-n", namespace],
        cluster_api_url,
        cluster_token,
    )
    _run_kubectl(
        ["delete", "job", job_name, "-n", namespace, "--ignore-not-found"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_wait:
        return False, (logs if ok_logs else out_wait) or "gallery job did not complete"
    return True, logs if ok_logs else ""


def enrich_gallery_entries(
    db: Session,
    target_node: str,
    models_out: List[Dict[str, Any]],
    *,
    gpu_free_mib: Optional[int] = None,
    gpu_total_mib: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Attach VRAM fit + serving deployment names to scanner rows."""
    from app.services.deployment_profiles import gallery_vram_fit

    enriched: List[Dict[str, Any]] = []
    for entry in models_out:
        item = dict(entry)
        directory = str(item.get("directory_name") or "")
        item["deployments"] = gallery_deployments_using_model(db, directory, target_node)
        meta = item.get("metadata") or {}
        weight_bytes = meta.get("weight_bytes") or item.get("size_bytes")
        try:
            weight_n = int(weight_bytes) if weight_bytes else None
        except (TypeError, ValueError):
            weight_n = None
        item["fit"] = gallery_vram_fit(
            weight_n,
            gpu_free_mib=gpu_free_mib,
            gpu_total_mib=gpu_total_mib,
        )
        enriched.append(item)
    return enriched


def list_gallery_models(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
    node: Optional[str] = None,
    namespace: str = "inference",
    include_gpu: bool = True,
) -> Tuple[bool, Any]:
    target_node, err = _resolve_default_node(db, cluster_api_url, cluster_token, node)
    if err or not target_node:
        return False, err or "node required"

    base = _gallery_base_path()
    job_name = _job_name("gallery-scan")
    ok, output = _run_node_job(
        job_name=job_name,
        namespace=namespace,
        target_node=target_node,
        job_kind=GALLERY_JOB_SCAN,
        image=settings.model_import_image,
        command=["python", "-u", "-c"],
        args=[_SCANNER_PYTHON],
        env=[{"name": "GALLERY_BASE", "value": base}],
        mounts=[{
            "name": "gallery-root",
            "hostPath": base,
            "mountPath": base,
            "readOnly": True,
            "hostPathType": "Directory",
        }],
        privileged=False,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        timeout_seconds=settings.gallery_scanner_timeout_seconds,
    )
    if not ok:
        return False, f"Gallery scan failed on node '{target_node}': {output}"

    try:
        parsed = json.loads((output or "").strip().split("\n")[-1])
    except (json.JSONDecodeError, IndexError):
        return False, f"Gallery scan returned invalid JSON: {output[:500]}"

    if parsed.get("error"):
        return False, parsed["error"]

    models_out = parsed.get("models") or []
    gpu_free_mib = gpu_total_mib = None
    if include_gpu:
        try:
            from app.services.deployment_profiles import pick_best_gpu_memory
            from app.services.gpu_device_service import list_node_gpu_devices

            ok_gpu, gpu_data = list_node_gpu_devices(
                db, cluster_api_url, cluster_token, target_node, namespace,
            )
            if ok_gpu and isinstance(gpu_data, dict):
                gpu_free_mib, gpu_total_mib = pick_best_gpu_memory(
                    gpu_data.get("devices") or [],
                )
        except Exception:
            logger.exception("Gallery GPU inventory failed on %s", target_node)

    enriched = enrich_gallery_entries(
        db, target_node, models_out,
        gpu_free_mib=gpu_free_mib,
        gpu_total_mib=gpu_total_mib,
    )
    return True, {
        "node": target_node,
        "base_path": base,
        "models": enriched,
        "disk_total_bytes": parsed.get("disk_total_bytes"),
        "disk_free_bytes": parsed.get("disk_free_bytes"),
    }


def find_gallery_model(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
    node: str,
    directory_name: str,
    namespace: str = "inference",
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    ok, data = list_gallery_models(
        db, cluster_api_url, cluster_token, node=node, namespace=namespace,
    )
    if not ok:
        return None, str(data)
    for m in data.get("models") or []:
        if m.get("directory_name") == directory_name:
            return m, None
    return None, f"Model '{directory_name}' not found on node '{node}'"


def gallery_deployments_using_model(
    db: Session,
    directory_name: str,
    target_node: str,
) -> List[str]:
    """Deployment names that reference this gallery model on the given node."""
    from app import models

    rows = (
        db.query(models.InferenceDeployment)
        .filter(
            models.InferenceDeployment.model_source == "gallery",
            models.InferenceDeployment.model_name == directory_name,
            models.InferenceDeployment.target_node == target_node,
        )
        .all()
    )
    return [r.name for r in rows if r.name]


def _active_gallery_import_for_model(
    cluster_api_url: str,
    cluster_token: str,
    directory_name: str,
    target_node: str,
    namespace: str,
) -> Optional[str]:
    from app.services.model_upload_service import list_import_jobs

    ok, data = list_import_jobs(namespace, cluster_api_url, cluster_token)
    if not ok:
        return None
    for job in data.get("jobs") or []:
        if (job.get("destination_kind") or "") != "gallery":
            continue
        if (job.get("gallery_model_name") or "") != directory_name:
            continue
        if (job.get("target_node") or "") != target_node:
            continue
        st = (job.get("status") or "").lower()
        if st in ("active", "pending"):
            return job.get("name") or "import job"
    return None


def delete_gallery_model(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
    directory_name: str,
    *,
    node: Optional[str] = None,
    namespace: str = "inference",
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Remove a staged gallery model directory from a node's hostPath gallery root."""
    dir_name, _, err = validate_gallery_model_name(directory_name)
    if err or not dir_name:
        return False, err or "invalid gallery model name", None

    target_node, node_err = _resolve_default_node(
        db, cluster_api_url, cluster_token, node,
    )
    if node_err or not target_node:
        return False, node_err or "node required", None

    using = gallery_deployments_using_model(db, dir_name, target_node)
    if using:
        joined = ", ".join(using)
        return (
            False,
            f"Cannot remove gallery folder while serving deployment(s) still use this model: "
            f"{joined}. Gallery remove only deletes staged files on disk — it does not stop "
            f"or delete running deployments. Delete the deployment from Serving → Models first "
            f"if you want to free this folder.",
            None,
        )

    active_job = _active_gallery_import_for_model(
        cluster_api_url, cluster_token, dir_name, target_node, namespace,
    )
    if active_job:
        return (
            False,
            f"Cannot delete while import job '{active_job}' is still running",
            None,
        )

    model_entry, find_err = find_gallery_model(
        db, cluster_api_url, cluster_token, target_node, dir_name, namespace,
    )
    if find_err:
        return False, find_err, None
    if not model_entry:
        return False, f"Model '{dir_name}' not found on node '{target_node}'", None

    base = _gallery_base_path()
    job_name = _job_name("gallery-del")
    ok, output = _run_node_job(
        job_name=job_name,
        namespace=namespace,
        target_node=target_node,
        job_kind=GALLERY_JOB_DELETE,
        image=settings.model_import_image,
        command=["python", "-u", "-c"],
        args=[_DELETE_PYTHON],
        env=[
            {"name": "GALLERY_BASE", "value": base},
            {"name": "MODEL_NAME", "value": dir_name},
        ],
        mounts=[{
            "name": "gallery-root",
            "hostPath": base,
            "mountPath": base,
            "readOnly": False,
            "hostPathType": "Directory",
        }],
        privileged=False,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        timeout_seconds=settings.gallery_scanner_timeout_seconds,
    )
    if not ok:
        return False, f"Gallery delete failed on node '{target_node}': {output}", None

    try:
        parsed = json.loads((output or "").strip().split("\n")[-1])
    except (json.JSONDecodeError, IndexError):
        return False, f"Gallery delete returned invalid JSON: {output[:500]}", None

    if parsed.get("error"):
        return False, str(parsed["error"]), None

    deleted_path = parsed.get("path") or model_entry.get("host_path") or gallery_model_host_path(base, dir_name)
    return (
        True,
        f"Removed staged model folder from disk: {deleted_path}. "
        f"Serving deployments were not changed.",
        {
            "node": target_node,
            "directory_name": dir_name,
            "deleted_path": deleted_path,
        },
    )


def resolve_gallery_vllm_source_image(
    gpu_count: int,
    db: Optional[Session] = None,
) -> str:
    """Pick GPU or CPU vLLM image for a Gallery deploy (both use imagePullPolicy: Never)."""
    overrides: Dict[str, Any] = {}
    if db is not None:
        from app.services import platform_settings_service as ps

        overrides = ps.get_gallery_ctr_job_overrides(db)
    if int(gpu_count or 0) <= 0:
        return (
            (overrides.get("vllm_cpu_source_image") or "").strip()
            or (settings.gallery_vllm_cpu_source_image or "").strip()
            or settings.gallery_vllm_source_image
        )
    return (
        (overrides.get("vllm_source_image") or "").strip()
        or settings.gallery_vllm_source_image
    )


def check_vllm_image_on_node(
    cluster_api_url: str,
    cluster_token: str,
    node: str,
    namespace: str = "inference",
    *,
    gpu_count: int = 1,
    db: Optional[Session] = None,
) -> Tuple[bool, Dict[str, Any]]:
    image = resolve_gallery_vllm_source_image(gpu_count, db=db)
    overrides: Dict[str, Any] = {}
    if db is not None:
        from app.services import platform_settings_service as ps

        overrides = ps.get_gallery_ctr_job_overrides(db)
    job_image = (overrides.get("image") or "").strip() or settings.gallery_ctr_image
    pull_policy = (overrides.get("image_pull_policy") or "").strip() or None
    job_name = _job_name("gallery-vllm")
    ok, output = _run_node_job(
        job_name=job_name,
        namespace=namespace,
        target_node=node,
        job_kind=GALLERY_JOB_VLLM_CHECK,
        image=job_image,
        command=["/bin/sh", "-c"],
        args=[_VLLM_CHECK_SHELL],
        env=[{"name": "CHECK_IMAGE", "value": image}],
        mounts=[],
        privileged=False,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        timeout_seconds=90,
        mount_containerd_socket=True,
        image_pull_policy=pull_policy,
    )
    present = False
    err_msg = None
    if ok and output.strip():
        try:
            parsed = json.loads(output.strip().split("\n")[-1])
            present = bool(parsed.get("present"))
            err_msg = parsed.get("error")
        except json.JSONDecodeError:
            err_msg = "invalid vllm check response"
    elif not ok:
        err_msg = output

    return True, {
        "node": node,
        "image": image,
        "present": present,
        "error": err_msg,
    }


def ensure_compat_image_tag(
    cluster_api_url: str,
    cluster_token: str,
    node: str,
    directory_name: str,
    namespace: str = "inference",
    *,
    gpu_count: int = 1,
    db: Optional[Session] = None,
) -> Tuple[bool, str, str]:
    """Optional bge-style ctr tag. Returns (ok, runtime_image, message)."""
    source = resolve_gallery_vllm_source_image(gpu_count, db=db)
    if not settings.gallery_use_compat_image_tags:
        return True, source, "using source image directly"

    overrides: Dict[str, Any] = {}
    if db is not None:
        from app.services import platform_settings_service as ps

        overrides = ps.get_gallery_ctr_job_overrides(db)
    job_image = (overrides.get("image") or "").strip() or settings.gallery_ctr_image
    pull_policy = (overrides.get("image_pull_policy") or "").strip() or None

    prefix = (settings.gallery_vllm_image_prefix or "vllm-openai").strip()
    target = f"{prefix}:{directory_name}"
    job_name = _job_name("gallery-ctr")
    ok, output = _run_node_job(
        job_name=job_name,
        namespace=namespace,
        target_node=node,
        job_kind=GALLERY_JOB_CTR_TAG,
        image=job_image,
        command=["/bin/sh", "-c"],
        args=[_CTR_TAG_SHELL],
        env=[
            {"name": "SOURCE_IMAGE", "value": source},
            {"name": "TARGET_IMAGE", "value": target},
        ],
        mounts=[],
        privileged=True,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        timeout_seconds=120,
        mount_containerd_socket=True,
        image_pull_policy=pull_policy,
    )
    if not ok:
        return False, source, f"ctr compat tag failed: {output}"
    return True, target, f"using compat image {target}"


def _parse_extra_args(extra_args: Optional[str]) -> List[str]:
    text = (extra_args or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"Invalid extra_args: {exc}") from exc


def _parse_env_vars(env_vars: Optional[str]) -> Dict[str, str]:
    """Parse a 'KEY=VALUE' per line block into a dict, skipping blanks/comments.

    Rejects keys that would silently override security-relevant container env
    (API key secret, GPU pin, air-gap offline flags).
    """
    reserved = frozenset({
        "VLLM_API_KEY",
        "NVIDIA_VISIBLE_DEVICES",
        "CUDA_VISIBLE_DEVICES",
        "NVIDIA_DRIVER_CAPABILITIES",
        "HF_HUB_OFFLINE",
        "TRANSFORMERS_OFFLINE",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "PATH",
    })
    parsed: Dict[str, str] = {}
    for raw_line in (env_vars or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid env_vars line (expected KEY=VALUE): {line}")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"Invalid environment variable name: {key!r}")
        if key in reserved:
            raise ValueError(
                f"env_vars must not override {key}; it is managed by the platform"
            )
        parsed[key] = value.strip()
    return parsed


_GPU_ONLY_CLI_FLAGS = frozenset({
    "--gpu-memory-utilization",
})


def _strip_gpu_only_cli_args(args: List[str]) -> List[str]:
    """Drop GPU-only vLLM flags (and their values) for CPU-only gallery deploys."""
    out: List[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _GPU_ONLY_CLI_FLAGS:
            if i + 1 < len(args) and not args[i + 1].startswith("-"):
                i += 2
            else:
                i += 1
            continue
        out.append(tok)
        i += 1
    return out


def _gallery_offline_env(use_shared_secret: bool, *, cpu_only: bool = False) -> List[Dict[str, Any]]:
    env: List[Dict[str, Any]] = [
        {"name": "HF_HUB_OFFLINE", "value": "1"},
        {"name": "TRANSFORMERS_OFFLINE", "value": "1"},
        {"name": "HF_HUB_DISABLE_TELEMETRY", "value": "1"},
        {"name": "VLLM_NO_USAGE_STATS", "value": "1"},
        {"name": "DO_NOT_TRACK", "value": "1"},
        {"name": "TOKENIZERS_PARALLELISM", "value": "true"},
        {"name": "OMP_NUM_THREADS", "value": "8"},
    ]
    if cpu_only:
        env.extend([
            {"name": "CUDA_VISIBLE_DEVICES", "value": ""},
            {"name": "VLLM_CPU_KVCACHE_SPACE", "value": "4"},
        ])
    if use_shared_secret:
        env.append({
            "name": "VLLM_API_KEY",
            "valueFrom": {
                "secretKeyRef": {"name": "vllm-api-key", "key": "api-key"},
            },
        })
    return env


def _shared_vllm_secret_exists(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> bool:
    ok, _ = _run_kubectl(
        ["get", "secret", "vllm-api-key", "-n", namespace],
        cluster_api_url,
        cluster_token,
    )
    return ok


def generate_gallery_vllm_deployment(
    *,
    name: str,
    namespace: str,
    directory_name: str,
    host_path: str,
    target_node: str,
    replicas: int,
    gpu_resource: str,
    gpu_count: int,
    cpu_request: str,
    cpu_limit: str,
    memory_request: str,
    memory_limit: str,
    vllm_image: str,
    extra_args: Optional[str],
    container_port: int = 8000,
    use_shared_secret: bool = False,
    per_deploy_secret_name: Optional[str] = None,
    env_vars: Optional[str] = None,
    gpu_pinning_enabled: bool = False,
    gpu_device_index: Optional[int] = None,
    gpu_device_uuid: Optional[str] = None,
    cdi_device: Optional[str] = None,
    runtime_class_name: Optional[str] = None,
) -> dict:
    mount_path = f"/models/{directory_name}"
    container_args: List[str] = [
        mount_path,
        "--served-model-name", directory_name,
        "--host", "0.0.0.0",
        "--port", str(container_port),
    ]
    parsed_extra = _parse_extra_args(extra_args)
    if gpu_count <= 0:
        parsed_extra = _strip_gpu_only_cli_args(parsed_extra)
    if gpu_count <= 0:
        joined = " ".join(parsed_extra)
        if "--disable-custom-all-reduce" not in joined:
            parsed_extra.append("--disable-custom-all-reduce")
    container_args.extend(parsed_extra)

    env = _gallery_offline_env(use_shared_secret, cpu_only=gpu_count <= 0 and not gpu_pinning_enabled)
    if gpu_pinning_enabled:
        by_name = {e["name"]: e for e in env if "name" in e}
        pin_env = {
            "NVIDIA_VISIBLE_DEVICES": "all",
            "CUDA_VISIBLE_DEVICES": str(
                gpu_device_index if gpu_device_index is not None else "0"
            ),
        }
        for key, value in pin_env.items():
            if key in by_name:
                by_name[key]["value"] = value
                by_name[key].pop("valueFrom", None)
            else:
                env.append({"name": key, "value": value})
    custom_env = _parse_env_vars(env_vars)
    if custom_env:
        by_name = {e["name"]: e for e in env if "name" in e}
        for key, value in custom_env.items():
            # Never replace a secretKeyRef / valueFrom entry with a plain value.
            existing = by_name.get(key)
            if existing is not None and "valueFrom" in existing:
                raise ValueError(
                    f"env_vars must not override {key}; it is managed by the platform"
                )
            if existing is not None:
                existing["value"] = value
                existing.pop("valueFrom", None)
            else:
                env.append({"name": key, "value": value})
    if per_deploy_secret_name and not use_shared_secret:
        env.append({
            "name": "VLLM_API_KEY",
            "valueFrom": {
                "secretKeyRef": {"name": per_deploy_secret_name, "key": "token"},
            },
        })

    container: Dict[str, Any] = {
        "name": "vllm",
        "image": vllm_image,
        "imagePullPolicy": "Never",
        "args": container_args,
        "env": env,
        "ports": [{"name": "http", "containerPort": container_port, "protocol": "TCP"}],
        "resources": {
            "requests": {"cpu": cpu_request, "memory": memory_request},
            "limits": {"cpu": cpu_limit, "memory": memory_limit},
        },
        "startupProbe": {
            "httpGet": {"path": "/health", "port": "http", "scheme": "HTTP"},
            "periodSeconds": 10,
            "timeoutSeconds": 5,
            "failureThreshold": 60,
        },
        "readinessProbe": {
            "httpGet": {"path": "/health", "port": "http", "scheme": "HTTP"},
            "periodSeconds": 10,
            "timeoutSeconds": 5,
            "failureThreshold": 6,
        },
        "livenessProbe": {
            "httpGet": {"path": "/health", "port": "http", "scheme": "HTTP"},
            "periodSeconds": 30,
            "timeoutSeconds": 5,
            "failureThreshold": 3,
        },
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "capabilities": {"drop": ["ALL"]},
        },
        "volumeMounts": [
            {"name": "model", "mountPath": mount_path, "readOnly": True},
            {"name": "shared-memory", "mountPath": "/dev/shm"},
            {"name": "temporary", "mountPath": "/tmp"},
        ],
    }
    if gpu_count > 0 and gpu_resource and not gpu_pinning_enabled:
        container["resources"]["requests"][gpu_resource] = str(gpu_count)
        container["resources"]["limits"][gpu_resource] = str(gpu_count)

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app": name,
                "app.kubernetes.io/name": name,
                "app.kubernetes.io/component": "inference",
                "app.kubernetes.io/managed-by": "weaverai",
                "weaverai.io/type": "inference",
                "weaverai.io/model-source": "gallery",
                "weaverai.io/gallery-model": directory_name,
                "weaverai.io/gallery-node": target_node,
            },
        },
        "spec": {
            "replicas": replicas,
            "revisionHistoryLimit": 2,
            "progressDeadlineSeconds": 600,
            "strategy": {"type": "Recreate"},
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {
                    "labels": {
                        "app": name,
                        "app.kubernetes.io/name": name,
                        "app.kubernetes.io/component": "inference",
                        "weaverai.io/type": "inference",
                        "weaverai.io/model-source": "gallery",
                        "weaverai.io/gallery-model": directory_name,
                    },
                    **(
                        {
                            "annotations": {
                                f"cdi.k8s.io/{name}": cdi_device,
                            }
                        }
                        if gpu_pinning_enabled and cdi_device
                        else {}
                    ),
                },
                "spec": {
                    "nodeName": target_node,
                    "nodeSelector": {"kubernetes.io/hostname": target_node},
                    **(
                        {"runtimeClassName": runtime_class_name or "nvidia"}
                        if gpu_pinning_enabled
                        else {}
                    ),
                    "terminationGracePeriodSeconds": 60,
                    "containers": [container],
                    "volumes": [
                        {"name": "model", "hostPath": {"path": host_path, "type": "Directory"}},
                        {"name": "shared-memory", "emptyDir": {"medium": "Memory", "sizeLimit": "2Gi"}},
                        {"name": "temporary", "emptyDir": {"sizeLimit": "4Gi"}},
                    ],
                },
            },
        },
    }


def wait_for_deployment_rollout(
    name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout_seconds: Optional[int] = None,
) -> Tuple[bool, str]:
    timeout = timeout_seconds or settings.gallery_rollout_timeout_seconds
    ok, out = _run_kubectl(
        [
            "rollout", "status", f"deployment/{name}",
            "-n", namespace,
            f"--timeout={timeout}s",
        ],
        cluster_api_url,
        cluster_token,
        timeout=timeout + 30,
    )
    if ok:
        return True, "Deployment rollout completed successfully"
    return False, out or "Deployment rollout timed out or failed"


def resolve_gallery_deploy_context(
    gallery_model_name: str,
    target_node: str,
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Returns (directory_name, k8s_name, host_path, error)."""
    directory_name, k8s_name, err = validate_gallery_model_name(gallery_model_name)
    if err:
        return None, None, None, err
    if not (target_node or "").strip():
        return None, None, None, "target_node is required for gallery deploy"
    try:
        host_path = gallery_model_host_path(_gallery_base_path(), directory_name or "")
    except ValueError as exc:
        return None, None, None, str(exc)
    return directory_name, k8s_name, host_path, None
