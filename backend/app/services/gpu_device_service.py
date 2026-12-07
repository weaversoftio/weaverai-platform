"""Discover physical GPUs on a node for gallery pinning."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Mapping, Optional, Tuple

from sqlalchemy.orm import Session

from app.config import settings
from app.services.deployment_profiles import committed_utilization_for_uuid
from app.services.kubectl_runner import run_kubectl as _run_kubectl
from app.services.model_gallery_service import (
    _job_name,
    _run_node_job,
)

logger = logging.getLogger(__name__)

GALLERY_JOB_GPU_INVENTORY = "gallery-gpu-inventory"

_GPU_INVENTORY_PYTHON = r'''
import csv, io, json, os, subprocess

def run(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)

def parse_csv(text):
    rows = []
    reader = csv.reader(io.StringIO(text.strip()))
    for row in reader:
        if not row:
            continue
        rows.append([c.strip() for c in row])
    return rows

rc, gpu_out, gpu_err = run([
    "nvidia-smi",
    "--query-gpu=index,uuid,name,memory.used,memory.total",
    "--format=csv,noheader,nounits",
])
devices = []
error = None
if rc != 0:
    error = (gpu_err or gpu_out or "nvidia-smi failed").strip()[:500]
else:
    for row in parse_csv(gpu_out):
        if len(row) < 5:
            continue
        try:
            index = int(row[0])
            used = int(float(row[3]))
            total = int(float(row[4]))
        except (TypeError, ValueError):
            continue
        devices.append({
            "index": index,
            "uuid": row[1],
            "name": row[2],
            "memory_used_mib": used,
            "memory_total_mib": total,
            "memory_free_mib": max(0, total - used),
            "cdi_device": None,
            "processes": [],
        })

rc, app_out, _ = run([
    "nvidia-smi",
    "--query-compute-apps=pid,used_memory,gpu_uuid",
    "--format=csv,noheader,nounits",
])
if rc == 0:
    by_uuid = {d["uuid"]: d for d in devices}
    for row in parse_csv(app_out):
        if len(row) < 3:
            continue
        uuid = row[2]
        target = by_uuid.get(uuid)
        if not target:
            continue
        try:
            pid = int(row[0])
            used = int(float(row[1]))
        except (TypeError, ValueError):
            continue
        target["processes"].append({"pid": pid, "used_memory_mib": used})

cdi_bins = [
    "/usr/local/nvidia/toolkit/nvidia-ctk",
    "/usr/bin/nvidia-ctk",
    "nvidia-ctk",
]
cdi_out = ""
for binary in cdi_bins:
    rc, out, err = run([binary, "cdi", "list"])
    if rc == 0 and out.strip():
        cdi_out = out
        break
for line in cdi_out.splitlines():
    line = line.strip()
    if not line or "=" not in line:
        continue
    for device in devices:
        uuid = device.get("uuid") or ""
        if uuid and uuid in line:
            device["cdi_device"] = line

print(json.dumps({"devices": devices, "error": error}))
'''


def _parse_inventory(output: str) -> Dict[str, Any]:
    text = (output or "").strip()
    if not text:
        return {"devices": [], "error": "empty gpu inventory output"}
    last = text.split("\n")[-1]
    try:
        parsed = json.loads(last)
    except json.JSONDecodeError:
        return {"devices": [], "error": f"invalid gpu inventory JSON: {text[:300]}"}
    if not isinstance(parsed, dict):
        return {"devices": [], "error": "gpu inventory is not an object"}
    return parsed


def node_dict_has_shared_gpu(data: Mapping[str, Any]) -> bool:
    """Detect NVIDIA time-slicing from a node JSON/dict.

    True when:
    - allocatable has ``nvidia.com/gpu.shared*``, or
    - allocatable ``nvidia.com/gpu`` is greater than GFD label
      ``nvidia.com/gpu.count`` and no ``nvidia.com/mig-*`` resources exist.

    Does not treat MIG slice counts as time-slicing.
    """
    meta = data.get("metadata") if isinstance(data.get("metadata"), Mapping) else {}
    labels = meta.get("labels") if isinstance(meta.get("labels"), Mapping) else {}
    status = data.get("status") if isinstance(data.get("status"), Mapping) else {}
    alloc = status.get("allocatable") if isinstance(status.get("allocatable"), Mapping) else {}

    if any(
        str(key).startswith("nvidia.com/gpu.shared") or "gpu.shared" in str(key)
        for key in alloc
    ):
        return True

    if any("mig-" in str(key) for key in alloc):
        return False

    raw_count = labels.get("nvidia.com/gpu.count")
    if raw_count is None:
        return False
    try:
        physical = int(str(raw_count).strip())
    except (TypeError, ValueError):
        return False
    if physical <= 0:
        return False

    raw_alloc = alloc.get("nvidia.com/gpu")
    if raw_alloc is None:
        return False
    try:
        schedulable = int(str(raw_alloc).strip())
    except (TypeError, ValueError):
        return False
    return schedulable > physical


def _node_has_shared_gpu(
    cluster_api_url: str,
    cluster_token: str,
    node: str,
) -> bool:
    ok, out = _run_kubectl(
        ["get", "node", node, "-o", "json"],
        cluster_api_url,
        cluster_token,
    )
    if not ok:
        return False
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return False
    if not isinstance(data, dict):
        return False
    return node_dict_has_shared_gpu(data)


def list_node_gpu_devices(
    db: Session,
    cluster_api_url: str,
    cluster_token: str,
    node: str,
    namespace: str = "inference",
) -> Tuple[bool, Any]:
    target = (node or "").strip()
    if not target:
        return False, "node is required"

    job_name = _job_name("gallery-gpu")
    env = [{"name": "NVIDIA_VISIBLE_DEVICES", "value": "all"}]
    ok, output = _run_node_job(
        job_name=job_name,
        namespace=namespace,
        target_node=target,
        job_kind=GALLERY_JOB_GPU_INVENTORY,
        image=settings.model_import_image,
        command=["python", "-u", "-c"],
        args=[_GPU_INVENTORY_PYTHON],
        env=env,
        mounts=[{
            "name": "nvidia-toolkit",
            "hostPath": "/usr/local/nvidia/toolkit",
            "mountPath": "/usr/local/nvidia/toolkit",
            "readOnly": True,
            "hostPathType": "DirectoryOrCreate",
        }],
        privileged=True,
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        timeout_seconds=90,
        runtime_class_name="nvidia",
    )
    if not ok:
        return False, f"GPU inventory failed on node '{target}': {output}"

    parsed = _parse_inventory(output)
    devices = parsed.get("devices") or []
    from app import models

    rows = (
        db.query(models.InferenceDeployment)
        .filter(models.InferenceDeployment.target_node == target)
        .all()
    )
    enriched: List[Dict[str, Any]] = []
    for device in devices:
        uuid = device.get("uuid")
        committed = committed_utilization_for_uuid(rows, uuid)
        item = dict(device)
        item["committed_utilization"] = committed
        enriched.append(item)

    return True, {
        "node": target,
        "time_slicing_enabled": _node_has_shared_gpu(
            cluster_api_url, cluster_token, target,
        ),
        "devices": enriched,
        "error": parsed.get("error"),
    }
