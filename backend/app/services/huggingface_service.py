"""
HuggingFace model downloads: one PVC per repo, mounted at /models/hf/<slug>/.
Inference and download jobs mount only that PVC for concurrent use across different models.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import yaml
from typing import Any, Dict, List, Optional, Tuple

from app.services.kubectl_runner import run_kubectl as _run_kubectl

logger = logging.getLogger(__name__)

SHARED_MODELS_MOUNT_PATH = "/models"
HF_DOWNLOAD_SUBDIR = "hf"
PVC_NAME_PREFIX = "weaverai-hf-"
# PVC metadata.name max 63; prefix is 12 chars → slug max 51
_MAX_SLUG_LEN = 63 - len(PVC_NAME_PREFIX)

LABEL_COMPONENT = "weaverai.io/component"
LABEL_JOB_TYPE = "weaverai.io/job-type"
LABEL_HF_MODEL_VALUE = "hf-model"
ANNOTATION_REPO_ID = "weaverai.io/repo-id"
LABEL_HF_SLUG = "weaverai.io/hf-slug"
LABEL_HF_DOWNLOAD_VALUE = "huggingface-download"

DISCOVERY_CACHE_TTL_SEC = 120
_discovery_cache: Dict[str, Any] = {"expires": 0.0, "items": [], "pvcs": []}


def hf_repo_slug(repo_id: str) -> str:
    """Directory segment under /models/hf/ and suffix for PVC name. Lowercase, DNS-friendly."""
    raw = re.sub(r"[^a-zA-Z0-9._-]+", "--", (repo_id or "").strip()).strip("-").lower()
    if not raw:
        raw = "model"
    if len(raw) <= _MAX_SLUG_LEN:
        return raw
    h = hashlib.sha256((repo_id or "").encode("utf-8")).hexdigest()[:10]
    head_len = _MAX_SLUG_LEN - 11
    head = raw[:head_len] if head_len > 0 else ""
    combined = f"{head}-{h}" if head else h
    return combined[:_MAX_SLUG_LEN]


def pvc_name_for_hf_repo(repo_id: str) -> str:
    """Kubernetes PVC name for a HuggingFace repo."""
    return f"{PVC_NAME_PREFIX}{hf_repo_slug(repo_id)}"[:63]


def pvc_name_from_directory_slug(slug: str) -> str:
    """PVC name when only the /models/hf/<slug> path segment is known."""
    s = (slug or "").strip().lower()
    if not s:
        return f"{PVC_NAME_PREFIX}model"[:63]
    return f"{PVC_NAME_PREFIX}{s}"[:63]


def hf_local_dir_for_repo(repo_id: str) -> str:
    """Absolute mount path for a repo's files on the shared layout."""
    return f"{SHARED_MODELS_MOUNT_PATH}/{HF_DOWNLOAD_SUBDIR}/{hf_repo_slug(repo_id)}"


def parse_hf_slug_from_model_name(model_name: str) -> Optional[str]:
    m = re.match(r"^/models/hf/([^/]+)", (model_name or "").strip())
    return m.group(1) if m else None


def parse_hf_mount_path_from_model_name(model_name: str) -> Optional[str]:
    slug = parse_hf_slug_from_model_name(model_name)
    if not slug:
        return None
    return f"{SHARED_MODELS_MOUNT_PATH}/{HF_DOWNLOAD_SUBDIR}/{slug}"


def resolve_hf_remote_storage(
    model_name: str,
    hf_repo_id: Optional[str],
    model_pvc_name: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Resolve PVC name and mount path for cluster (remote) inference.
    Returns (pvc_name, mount_path, error_message).
    """
    mn = (model_name or "").strip()
    rid = (hf_repo_id or "").strip()
    pvc_explicit = (model_pvc_name or "").strip()

    if pvc_explicit:
        if rid:
            return pvc_explicit, hf_local_dir_for_repo(rid), None
        mp = parse_hf_mount_path_from_model_name(mn)
        if mp:
            return pvc_explicit, mp, None
        return None, None, "model_pvc_name requires hf_repo_id or model_name under /models/hf/..."

    if rid:
        return pvc_name_for_hf_repo(rid), hf_local_dir_for_repo(rid), None

    slug = parse_hf_slug_from_model_name(mn)
    if not slug:
        return None, None, "Cluster models require model_name under /models/hf/... or hf_repo_id"

    return pvc_name_from_directory_slug(slug), f"{SHARED_MODELS_MOUNT_PATH}/{HF_DOWNLOAD_SUBDIR}/{slug}", None


def _default_storage_class() -> Optional[str]:
    sc = (os.environ.get("WEAVERAI_SHARED_MODELS_STORAGE_CLASS") or "").strip()
    return sc or None


def _namespace_manifest(namespace: str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": namespace},
    }


def ensure_inference_namespace(
    *,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """Ensure the target namespace exists (required before Jobs/Deployments). Idempotent."""
    ns_yaml = yaml.dump(_namespace_manifest(namespace))
    ok_ns, out_ns = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=ns_yaml,
    )
    if not ok_ns:
        return False, (out_ns or f"Failed to ensure namespace '{namespace}'").strip()
    return True, f"Namespace '{namespace}' ready"


def generate_hf_model_pvc_manifest(
    *,
    name: str,
    namespace: str,
    repo_id: str,
    storage_size: str,
    storage_class_name: Optional[str] = None,
) -> dict:
    slug = hf_repo_slug(repo_id)
    spec: Dict[str, Any] = {
        "accessModes": ["ReadWriteOnce"],
        "volumeMode": "Filesystem",
        "resources": {"requests": {"storage": storage_size}},
    }
    sc = (storage_class_name or "").strip() or _default_storage_class()
    if sc:
        spec["storageClassName"] = sc
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                LABEL_COMPONENT: LABEL_HF_MODEL_VALUE,
                LABEL_HF_SLUG: slug[:63],
            },
            "annotations": {
                ANNOTATION_REPO_ID: repo_id,
            },
        },
        "spec": spec,
    }


def apply_hf_model_pvc(
    *,
    repo_id: str,
    namespace: str,
    storage_size: str,
    cluster_api_url: str,
    cluster_token: str,
    storage_class_name: Optional[str] = None,
) -> Tuple[bool, str, str]:
    """Idempotent apply of the per-repo PVC. Returns (ok, message, pvc_name)."""
    pvc_name = pvc_name_for_hf_repo(repo_id)
    manifest = generate_hf_model_pvc_manifest(
        name=pvc_name,
        namespace=namespace,
        repo_id=repo_id,
        storage_size=storage_size,
        storage_class_name=storage_class_name,
    )
    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=yaml.dump(manifest),
    )
    if not ok:
        return False, (out or "Failed to apply PVC").strip(), pvc_name
    return True, f"PVC '{pvc_name}' applied", pvc_name


def wait_for_hf_pvc_bound(
    pvc_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout_seconds: int = 180,
) -> Tuple[bool, str]:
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
        timeout=timeout_seconds + 20,
    )
    if ok:
        return True, f"PVC '{pvc_name}' is bound"

    ok_desc, out_desc = _run_kubectl(
        ["describe", "pvc", pvc_name, "-n", namespace],
        cluster_api_url,
        cluster_token,
    )
    detail = out_desc if ok_desc and out_desc.strip() else out
    if "WaitForFirstConsumer" in (detail or ""):
        return True, (
            f"PVC '{pvc_name}' uses WaitForFirstConsumer; proceeding so the download job can bind storage."
        )
    return False, f"PVC '{pvc_name}' not bound in '{namespace}'. {detail or out}"


def _wait_job_done(
    name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout_seconds: int = 600,
    poll_sec: int = 3,
) -> Tuple[bool, str]:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        ok, out = _run_kubectl(
            ["get", "job", name, "-n", namespace, "-o", "json"],
            cluster_api_url,
            cluster_token,
        )
        if not ok:
            time.sleep(poll_sec)
            continue
        try:
            st = (json.loads(out or "{}").get("status")) or {}
            if st.get("succeeded"):
                return True, "complete"
            if st.get("failed"):
                return False, "Job failed"
        except Exception:
            pass
        time.sleep(poll_sec)
    return False, "timeout waiting for job"


def start_hf_download_job(
    *,
    repo_id: str,
    revision: Optional[str],
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    storage_size: str,
    storage_class_name: Optional[str] = None,
    hf_token: Optional[str] = None,
) -> Tuple[bool, str, Optional[str]]:
    """
    Create a Job that snapshot_download's into the per-repo PVC mounted at hf_local_dir_for_repo.
    """
    local_dir = hf_local_dir_for_repo(repo_id)
    slug_part = re.sub(r"[^a-z0-9-]+", "-", repo_id.lower())[:40].strip("-") or "model"
    job_name = f"hf-dl-{slug_part}-{int(time.time())}"[:63].strip("-")

    ok_p, msg_p, pvc_name = apply_hf_model_pvc(
        repo_id=repo_id,
        namespace=namespace,
        storage_size=storage_size,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        storage_class_name=storage_class_name,
    )
    if not ok_p:
        return False, msg_p, None

    # Do not block the HTTP request on PVC binding (avoids 504 behind short gateway timeouts).
    # The Job pod stays Pending until the volume is ready; WaitForFirstConsumer SCs bind on schedule.

    secret_env = []
    if hf_token:
        secret_name = f"{job_name}-hf-token"
        secret_yaml = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": secret_name, "namespace": namespace},
            "type": "Opaque",
            "stringData": {"token": hf_token},
        }
        ok_s, out_s = _run_kubectl(
            ["apply", "-f", "-"],
            cluster_api_url,
            cluster_token,
            stdin_data=yaml.dump(secret_yaml),
        )
        if not ok_s:
            return False, out_s or "failed to create HF token secret", None
        secret_env = [
            {
                "name": "HF_TOKEN",
                "valueFrom": {
                    "secretKeyRef": {"name": secret_name, "key": "token"},
                },
            }
        ]

    bash_script = """set -euo pipefail
pip install --no-cache-dir -q 'huggingface_hub>=0.23.0' 'hf_transfer>=0.1.6'
export HF_HUB_ENABLE_HF_TRANSFER=1
python -u <<'PY'
import os, json
from huggingface_hub import snapshot_download
repo = os.environ["HF_REPO"]
rev = os.environ.get("HF_REVISION") or None
rev = rev if rev else None
dest = os.environ["HF_LOCAL_DIR"]
os.makedirs(dest, exist_ok=True)
snapshot_download(repo_id=repo, revision=rev, local_dir=dest, local_dir_use_symlinks=False)
print(json.dumps({"ok": True, "local_dir": dest}))
PY
"""

    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": job_name,
            "namespace": namespace,
            "labels": {
                LABEL_COMPONENT: LABEL_HF_DOWNLOAD_VALUE,
                LABEL_JOB_TYPE: "hf-snapshot",
            },
        },
        "spec": {
            "ttlSecondsAfterFinished": 86400,
            "backoffLimit": 0,
            "template": {
                "metadata": {
                    "labels": {
                        LABEL_COMPONENT: LABEL_HF_DOWNLOAD_VALUE,
                    }
                },
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [
                        {
                            "name": "download",
                            "image": "python:3.11-slim",
                            "imagePullPolicy": "IfNotPresent",
                            "command": ["/bin/bash", "-c"],
                            "args": [bash_script],
                            "env": [
                                {"name": "HF_REPO", "value": repo_id},
                                {"name": "HF_REVISION", "value": revision or ""},
                                {"name": "HF_LOCAL_DIR", "value": local_dir},
                            ]
                            + secret_env,
                            "volumeMounts": [{"name": "models", "mountPath": local_dir}],
                        }
                    ],
                    "volumes": [
                        {
                            "name": "models",
                            "persistentVolumeClaim": {"claimName": pvc_name},
                        }
                    ],
                },
            },
        },
    }

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=yaml.dump(job),
    )
    if not ok:
        return False, out or "failed to create download job", None
    return True, f"Download job '{job_name}' created", job_name


def _download_job_status_label(st: Optional[dict]) -> str:
    st = st or {}
    active = st.get("active") or 0
    try:
        active_n = int(active)
    except (TypeError, ValueError):
        active_n = 0
    if active_n > 0:
        return "Active"
    if st.get("succeeded"):
        return "Succeeded"
    if st.get("failed"):
        return "Failed"
    return "Pending"


def _env_from_pod_template(item: dict, env_name: str) -> str:
    spec = item.get("spec") or {}
    tpl = spec.get("template") or {}
    pod_spec = tpl.get("spec") or {}
    for c in pod_spec.get("containers") or []:
        for e in c.get("env") or []:
            if e.get("name") == env_name:
                val = e.get("value")
                if val is not None:
                    return str(val)
    return ""


def _pvc_claim_from_job(item: dict) -> str:
    spec = item.get("spec") or {}
    tpl = spec.get("template") or {}
    pod_spec = tpl.get("spec") or {}
    for vol in pod_spec.get("volumes") or []:
        pvc = vol.get("persistentVolumeClaim") or {}
        cn = pvc.get("claimName")
        if cn:
            return str(cn)
    return ""


def _hf_pvc_storage_by_name(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Dict[str, Dict[str, Optional[str]]]:
    ok, out = _run_kubectl(
        [
            "get",
            "pvc",
            "-n",
            namespace,
            "-l",
            f"{LABEL_COMPONENT}={LABEL_HF_MODEL_VALUE}",
            "-o",
            "json",
        ],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return {}
    try:
        data = json.loads(out or "{}")
        result: Dict[str, Dict[str, Optional[str]]] = {}
        for item in data.get("items", []):
            md = item.get("metadata", {}) or {}
            name = md.get("name")
            if not name:
                continue
            spec = item.get("spec", {}) or {}
            st = item.get("status", {}) or {}
            req = (spec.get("resources", {}) or {}).get("requests", {}) or {}
            cap = st.get("capacity", {}) or {}
            result[str(name)] = {
                "storage_request": req.get("storage"),
                "capacity": cap.get("storage"),
            }
        return result
    except Exception:
        return {}


def list_hf_download_jobs(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Any]:
    ok, out = _run_kubectl(
        [
            "get",
            "jobs",
            "-n",
            namespace,
            "-l",
            f"{LABEL_COMPONENT}={LABEL_HF_DOWNLOAD_VALUE}",
            "-o",
            "json",
        ],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, out
    try:
        data = json.loads(out or "{}")
        pvc_sizes = _hf_pvc_storage_by_name(namespace, cluster_api_url, cluster_token)
        items = []
        for item in data.get("items", []):
            md = item.get("metadata", {})
            st = item.get("status", {}) or {}
            pvc_name = _pvc_claim_from_job(item)
            sz = pvc_sizes.get(pvc_name, {}) if pvc_name else {}
            items.append(
                {
                    "name": md.get("name"),
                    "creationTimestamp": md.get("creationTimestamp"),
                    "succeeded": st.get("succeeded"),
                    "failed": st.get("failed"),
                    "active": st.get("active"),
                    "status": _download_job_status_label(st),
                    "repo_id": _env_from_pod_template(item, "HF_REPO"),
                    "pvc_name": pvc_name or None,
                    "storage_request": sz.get("storage_request"),
                    "capacity": sz.get("capacity"),
                }
            )
        items.sort(key=lambda x: x.get("creationTimestamp") or "", reverse=True)
        return True, {"jobs": items}
    except Exception as e:
        return False, str(e)


def _is_not_found_error(output: str) -> bool:
    text = (output or "").lower()
    return "notfound" in text or "not found" in text


def _get_hf_download_job_json(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Optional[dict], str]:
    ok_g, out_g = _run_kubectl(
        ["get", "job", job_name, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_g:
        if _is_not_found_error(out_g):
            return True, None, ""
        return False, None, out_g or f"Job '{job_name}' not found"
    try:
        job_obj = json.loads(out_g or "{}")
        labels = (job_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_HF_DOWNLOAD_VALUE:
            return False, None, "Refusing to operate on non-HuggingFace download job"
        return True, job_obj, ""
    except Exception as e:
        return False, None, str(e)


def _delete_hf_job_secret(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> None:
    # HF token secret naming follows start_hf_download_job()
    _run_kubectl(
        ["delete", "secret", f"{job_name}-hf-token", "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )


def _delete_associated_hf_pvc_if_present(
    *,
    pvc_name: Optional[str],
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    """
    Delete associated HF model PVC when present.
    Returns (ok, message). ok=False only for actionable delete failures.
    """
    claim = (pvc_name or "").strip()
    if not claim:
        return True, "no associated PVC"

    ok_get, out_get = _run_kubectl(
        ["get", "pvc", claim, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_get:
        if _is_not_found_error(out_get):
            return True, f"PVC '{claim}' already removed"
        return False, out_get or f"Failed to inspect PVC '{claim}'"

    try:
        pvc_obj = json.loads(out_get or "{}")
        labels = (pvc_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_HF_MODEL_VALUE:
            return False, f"Refusing to delete associated non-HF PVC '{claim}'"
    except Exception as e:
        return False, f"Failed to parse PVC '{claim}': {e}"

    ok_del, out_del = _run_kubectl(
        ["delete", "pvc", claim, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_del and not _is_not_found_error(out_del):
        return False, out_del or f"Failed to delete PVC '{claim}'"

    return True, f"PVC '{claim}' deleted"


def _terminate_hf_download_job_resources(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_j, out_j = _run_kubectl(
        ["delete", "job", job_name, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_j and not _is_not_found_error(out_j):
        return False, out_j or "delete failed"

    # Best-effort: force-delete any lingering pods from this Job.
    _run_kubectl(
        [
            "delete",
            "pod",
            "-l",
            f"job-name={job_name}",
            "-n",
            namespace,
            "--ignore-not-found",
            "--wait=false",
            "--grace-period=0",
            "--force",
        ],
        cluster_api_url,
        cluster_token,
    )
    _delete_hf_job_secret(job_name, namespace, cluster_api_url, cluster_token)
    return True, ""


def delete_hf_download_job(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_job, job_obj, err = _get_hf_download_job_json(job_name, namespace, cluster_api_url, cluster_token)
    if not ok_job:
        return False, err
    pvc_name = _pvc_claim_from_job(job_obj) if job_obj else ""
    if job_obj is None:
        _delete_hf_job_secret(job_name, namespace, cluster_api_url, cluster_token)
        ok_pvc, msg_pvc = _delete_associated_hf_pvc_if_present(
            pvc_name=pvc_name,
            namespace=namespace,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' already removed; {msg_pvc}"
        return True, f"Job '{job_name}' already removed; {msg_pvc}"
    ok, out = _terminate_hf_download_job_resources(job_name, namespace, cluster_api_url, cluster_token)
    if not ok:
        return False, out
    ok_pvc, msg_pvc = _delete_associated_hf_pvc_if_present(
        pvc_name=pvc_name,
        namespace=namespace,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
    )
    if not ok_pvc:
        return False, f"Job '{job_name}' deleted; {msg_pvc}"
    return True, f"Job '{job_name}' deleted; {msg_pvc}"


def stop_hf_download_job(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_job, job_obj, err = _get_hf_download_job_json(job_name, namespace, cluster_api_url, cluster_token)
    if not ok_job:
        return False, err
    pvc_name = _pvc_claim_from_job(job_obj) if job_obj else ""
    if job_obj is None:
        _delete_hf_job_secret(job_name, namespace, cluster_api_url, cluster_token)
        ok_pvc, msg_pvc = _delete_associated_hf_pvc_if_present(
            pvc_name=pvc_name,
            namespace=namespace,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' already stopped or removed; {msg_pvc}"
        return True, f"Job '{job_name}' already stopped or removed; {msg_pvc}"

    status = _download_job_status_label((job_obj.get("status") or {}))
    if status in ("Succeeded", "Failed"):
        ok_pvc, msg_pvc = _delete_associated_hf_pvc_if_present(
            pvc_name=pvc_name,
            namespace=namespace,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
        )
        if not ok_pvc:
            return False, f"Job '{job_name}' is already {status.lower()}; {msg_pvc}"
        return True, f"Job '{job_name}' is already {status.lower()}; {msg_pvc}"

    ok, out = _terminate_hf_download_job_resources(job_name, namespace, cluster_api_url, cluster_token)
    if not ok:
        return False, out
    ok_pvc, msg_pvc = _delete_associated_hf_pvc_if_present(
        pvc_name=pvc_name,
        namespace=namespace,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
    )
    if not ok_pvc:
        return False, f"Job '{job_name}' stopped; {msg_pvc}"
    return True, f"Job '{job_name}' stopped; {msg_pvc}"


def _find_pods_using_pvc(
    pvc_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, List[dict], str]:
    """Return (ok, pods_referencing_pvc, err). Each pod dict is the raw pod item."""
    ok, out = _run_kubectl(
        ["get", "pods", "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, [], out or "failed to list pods"
    try:
        items = (json.loads(out or "{}") or {}).get("items", [])
    except Exception as e:
        return False, [], str(e)
    matches = []
    for pod in items:
        vols = ((pod.get("spec") or {}).get("volumes")) or []
        for v in vols:
            if (v.get("persistentVolumeClaim") or {}).get("claimName") == pvc_name:
                matches.append(pod)
                break
    return True, matches, ""


def delete_hf_model_pvc(
    pvc_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, str]:
    ok_g, out_g = _run_kubectl(
        ["get", "pvc", pvc_name, "-n", namespace, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_g:
        return False, out_g or f"PVC '{pvc_name}' not found"
    try:
        pvc_obj = json.loads(out_g or "{}")
        labels = (pvc_obj.get("metadata") or {}).get("labels") or {}
        if labels.get(LABEL_COMPONENT) != LABEL_HF_MODEL_VALUE:
            return False, "Refusing to delete: not a WeaverAI HuggingFace model volume"
    except Exception as e:
        return False, str(e)

    ok_pods, pods, err_pods = _find_pods_using_pvc(pvc_name, namespace, cluster_api_url, cluster_token)
    if not ok_pods:
        return False, err_pods or f"Failed to check pods using PVC '{pvc_name}'"

    safe_job_names = set()
    for pod in pods:
        pod_labels = (pod.get("metadata") or {}).get("labels") or {}
        phase = (pod.get("status") or {}).get("phase")
        job_name = pod_labels.get("job-name")
        is_terminal = phase in ("Succeeded", "Failed")
        if pod_labels.get(LABEL_COMPONENT) == LABEL_HF_DOWNLOAD_VALUE and job_name and is_terminal:
            safe_job_names.add(job_name)
            continue
        pod_name = (pod.get("metadata") or {}).get("name", "unknown")
        if pod_labels.get(LABEL_COMPONENT) == LABEL_HF_DOWNLOAD_VALUE:
            return False, (
                f"Cannot delete PVC '{pvc_name}': a HuggingFace download job is still using it "
                f"(pod '{pod_name}', status '{phase or 'Unknown'}'). Stop or wait for the download to finish first."
            )
        deployment_hint = pod_labels.get("app")
        where = f"deployment '{deployment_hint}'" if deployment_hint else f"pod '{pod_name}'"
        return False, (
            f"Cannot delete PVC '{pvc_name}': it is currently in use by {where}. "
            f"Stop the inference deployment using this model before deleting its volume."
        )

    for job_name in safe_job_names:
        _terminate_hf_download_job_resources(job_name, namespace, cluster_api_url, cluster_token)

    ok, out = _run_kubectl(
        ["delete", "pvc", pvc_name, "-n", namespace, "--ignore-not-found", "--wait=false"],
        cluster_api_url,
        cluster_token,
    )
    if not ok and not _is_not_found_error(out):
        return False, out or "delete failed"
    return True, f"PVC '{pvc_name}' deletion initiated; it may take a few seconds to fully release."


def get_job_logs(
    job_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    tail_lines: int = 500,
) -> Tuple[bool, str]:
    ok_p, out_p = _run_kubectl(
        [
            "get",
            "pods",
            "-n",
            namespace,
            "-l",
            f"job-name={job_name}",
            "-o",
            "jsonpath={.items[0].metadata.name}",
        ],
        cluster_api_url,
        cluster_token,
    )
    if not ok_p or not (out_p or "").strip():
        return False, "No pod found for job yet"
    pod_name = out_p.strip()
    return _run_kubectl(
        ["logs", pod_name, "-n", namespace, f"--tail={tail_lines}"],
        cluster_api_url,
        cluster_token,
    )


def list_hf_model_pvcs_json(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Tuple[bool, Any]:
    ok, out = _run_kubectl(
        [
            "get",
            "pvc",
            "-n",
            namespace,
            "-l",
            f"{LABEL_COMPONENT}={LABEL_HF_MODEL_VALUE}",
            "-o",
            "json",
        ],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False, out
    try:
        return True, json.loads(out or "{}")
    except Exception as e:
        return False, str(e)


def _pvc_summary(item: dict) -> dict:
    md = item.get("metadata", {}) or {}
    spec = item.get("spec", {}) or {}
    st = item.get("status", {}) or {}
    ann = md.get("annotations", {}) or {}
    labels = md.get("labels", {}) or {}
    cap = st.get("capacity", {}) or {}
    req = (spec.get("resources", {}) or {}).get("requests", {}) or {}
    return {
        "name": md.get("name"),
        "repo_id": ann.get(ANNOTATION_REPO_ID, ""),
        "hf_slug": labels.get(LABEL_HF_SLUG) or labels.get("hf-slug"),
        "phase": st.get("phase"),
        "capacity": cap.get("storage"),
        "storage_request": req.get("storage"),
        "storage_class_name": spec.get("storageClassName"),
        "terminating": md.get("deletionTimestamp") is not None,
    }


def _run_single_pvc_index_job(
    *,
    pvc_name: str,
    slug: str,
    repo_id: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    job_wait_timeout_seconds: int = 120,
) -> Tuple[bool, List[dict], str]:
    """Mount one PVC at /data; emit file paths under /models/hf/<slug>/."""
    job_name = f"hf-idx-{int(time.time())}-{pvc_name}"[:63].strip("-")
    indexer_script = r"""import os, json
slug = os.environ["HF_SLUG"]
repo_id = os.environ.get("HF_REPO_ID", "")
pvc_name = os.environ.get("HF_PVC_NAME", "")
root = "/data"
out = []
count = 0
for dirpath, _dn, filenames in os.walk(root):
    for fn in filenames:
        if count >= 2000:
            break
        if fn.endswith(('.gguf', '.safetensors', '.bin')) or fn in ('config.json', 'tokenizer.json'):
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            full = "/models/hf/" + slug + "/" + rel
            out.append({"path": full, "name": fn, "kind": "file", "repo_id": repo_id, "pvc_name": pvc_name, "hf_slug": slug})
            count += 1
    if count >= 2000:
        break
print(json.dumps({"items": out}))
"""

    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": job_name,
            "namespace": namespace,
            "labels": {LABEL_COMPONENT: "huggingface-index"},
        },
        "spec": {
            "ttlSecondsAfterFinished": 300,
            "backoffLimit": 0,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [
                        {
                            "name": "index",
                            "image": "python:3.11-slim",
                            "command": ["python", "-c", indexer_script],
                            "env": [
                                {"name": "HF_SLUG", "value": slug},
                                {"name": "HF_REPO_ID", "value": repo_id},
                                {"name": "HF_PVC_NAME", "value": pvc_name},
                            ],
                            "volumeMounts": [{"name": "models", "mountPath": "/data"}],
                        }
                    ],
                    "volumes": [
                        {
                            "name": "models",
                            "persistentVolumeClaim": {"claimName": pvc_name},
                        }
                    ],
                }
            },
        },
    }

    ok, out = _run_kubectl(
        ["apply", "-f", "-"],
        cluster_api_url,
        cluster_token,
        stdin_data=yaml.dump(job),
    )
    if not ok:
        return False, [], out or ""

    ok_w, _ = _wait_job_done(
        job_name,
        namespace,
        cluster_api_url,
        cluster_token,
        timeout_seconds=job_wait_timeout_seconds,
    )
    if not ok_w:
        _run_kubectl(
            ["delete", "job", job_name, "-n", namespace, "--ignore-not-found"],
            cluster_api_url,
            cluster_token,
        )
        return False, [], "Indexer job did not complete in time"

    ok_l, log_out = get_job_logs(job_name, namespace, cluster_api_url, cluster_token, tail_lines=5000)
    _run_kubectl(
        ["delete", "job", job_name, "-n", namespace, "--ignore-not-found"],
        cluster_api_url,
        cluster_token,
    )
    if not ok_l:
        return False, [], log_out

    try:
        lines = [ln.strip() for ln in (log_out or "").splitlines() if ln.strip()]
        payload = None
        for line in reversed(lines):
            if line.startswith("{"):
                payload = json.loads(line)
                break
        items = (payload or {}).get("items") or []
        return True, items, ""
    except Exception as e:
        return False, [], str(e)


def run_model_discovery(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    *,
    index_files: bool = False,
) -> Tuple[bool, Any]:
    """
    List HF model PVCs (fast). Optional per-PVC index Jobs when index_files=True.
    Default index_files=False avoids long requests (504 behind short gateway timeouts).
    """
    global _discovery_cache
    now = time.time()
    ok_list, data = list_hf_model_pvcs_json(namespace, cluster_api_url, cluster_token)
    if not ok_list:
        return False, data

    pvc_items = data.get("items", []) if isinstance(data, dict) else []
    pvcs_out = [_pvc_summary(p) for p in pvc_items]

    # Fast path: fresh PVC list + last indexed file list (no Jobs).
    if not index_files:
        stale_items = _discovery_cache.get("items") or []
        return True, {
            "items": stale_items,
            "pvcs": pvcs_out,
            "cached": _discovery_cache.get("expires", 0) > now and bool(stale_items),
            "indexing_skipped": True,
        }

    # Deep index: bounded total time (default 90s) so gateways do not return 504.
    max_total = float((os.environ.get("WEAVERAI_HF_INDEX_MAX_SECONDS") or "90").strip() or "90")
    deadline = time.monotonic() + max_total
    merged_files: List[dict] = []
    indexing_partial = False

    for p in pvc_items:
        if time.monotonic() >= deadline:
            indexing_partial = True
            break
        md = p.get("metadata", {}) or {}
        name = md.get("name")
        labels = md.get("labels", {}) or {}
        ann = md.get("annotations", {}) or {}
        slug = labels.get(LABEL_HF_SLUG) or ""
        repo_id = ann.get(ANNOTATION_REPO_ID) or ""
        if not name:
            continue
        if not slug and repo_id:
            slug = hf_repo_slug(repo_id)
        if not slug:
            continue
        remaining = deadline - time.monotonic()
        if remaining < 8:
            indexing_partial = True
            break
        per_job_timeout = int(min(180, max(15, remaining)))
        ok_i, items, _err = _run_single_pvc_index_job(
            pvc_name=name,
            slug=slug,
            repo_id=repo_id or "",
            namespace=namespace,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            job_wait_timeout_seconds=per_job_timeout,
        )
        if ok_i:
            merged_files.extend(items)

    _discovery_cache = {
        "expires": now + DISCOVERY_CACHE_TTL_SEC,
        "items": merged_files,
        "pvcs": pvcs_out,
    }
    return True, {
        "items": merged_files,
        "pvcs": pvcs_out,
        "cached": False,
        "indexing_partial": indexing_partial,
    }
