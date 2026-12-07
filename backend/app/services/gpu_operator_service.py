"""
Service for managing NVIDIA GPU Operator installation and status.
Status is always fetched from the cluster directly, not from the database.
"""
from app.k8s_tls import K8S_VERIFY_SSL
import os
import subprocess
import logging
import tempfile
import glob as glob_module
import json
import re
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
from datetime import datetime
from kubernetes import client
from kubernetes.stream import stream
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session
from app import models
from app.catalog_paths import get_catalog_root
import yaml

logger = logging.getLogger(__name__)

GPU_OPERATOR_NAMESPACE = "gpu-operator"
GPU_OPERATOR_RELEASE = "gpu-operator"


def _gpu_operator_dir() -> Path:
    return get_catalog_root() / "gpu-operator"


MIG_CONFIG_LABEL_KEY = "nvidia.com/mig.config"
MIG_PROFILE_REGEX = re.compile(r"(\d+g\.\d+gb)", re.IGNORECASE)
GPU_OPERATOR_COMPONENT_NAME = "gpu-operator"


def _get_cluster_info(db: Session) -> Optional[Dict[str, str]]:
    """Get the currently connected cluster info."""
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        return None
    return {
        "api_url": cluster.api_url,
        "token": cluster.token,
    }


def _create_api_client(cluster_info: Dict[str, str]) -> client.ApiClient:
    """Create a Kubernetes API client from cluster info."""
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    return client.ApiClient(configuration)


def _create_kubeconfig(cluster_api_url: str, cluster_token: str) -> str:
    """Create a temporary kubeconfig file and return its path."""
    kubeconfig_content = f"""apiVersion: v1
kind: Config
clusters:
- cluster:
    server: {cluster_api_url}
    insecure-skip-tls-verify: true
  name: weaverai-cluster
contexts:
- context:
    cluster: weaverai-cluster
    user: weaverai-user
  name: weaverai-context
current-context: weaverai-context
users:
- name: weaverai-user
  user:
    token: {cluster_token}
"""
    fd, kubeconfig_path = tempfile.mkstemp(suffix=".yaml", prefix="kubeconfig-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(kubeconfig_content)
    except Exception:
        os.close(fd)
        raise
    return kubeconfig_path


def _run_helm_command(
    cmd: List[str],
    cluster_api_url: str,
    cluster_token: str,
    cwd: Optional[str] = None,
) -> Tuple[bool, str]:
    """Run a helm command with cluster credentials."""
    kubeconfig_path = _create_kubeconfig(cluster_api_url, cluster_token)
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path

    try:
        full_cmd = ["helm"] + cmd
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            env=env,
            cwd=cwd,
            timeout=600,
        )
        success = result.returncode == 0
        output = result.stdout + result.stderr
        return success, output
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            if os.path.exists(kubeconfig_path):
                os.unlink(kubeconfig_path)
        except Exception:
            pass


def _find_chart_file() -> Optional[Path]:
    """Find the GPU Operator .tgz chart in the chart directory."""
    if not _gpu_operator_dir().exists():
        return None
    tgz_files = list(_gpu_operator_dir().glob("gpu-operator*.tgz"))
    if not tgz_files:
        return None
    # Return the first match (there should be only one)
    return tgz_files[0]


def _parse_per_node_overrides(raw_value: Optional[str]) -> List[Dict[str, Any]]:
    """Parse per-node overrides JSON from database into a list."""
    if not raw_value:
        return []
    try:
        parsed = json.loads(raw_value)
        if isinstance(parsed, list):
            return parsed
    except Exception:
        pass
    return []


def _get_or_create_gpu_operator_config(db: Session) -> models.GPUOperatorConfig:
    """Get singleton GPU Operator config row (create with defaults if missing)."""
    config = db.query(models.GPUOperatorConfig).order_by(models.GPUOperatorConfig.id.asc()).first()
    if config:
        return config

    config = models.GPUOperatorConfig(
        mig_manager_enabled=True,
        mig_strategy="single",
        per_node_overrides_json="[]",
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def _get_or_create_gpu_operator_component(db: Session) -> models.InfrastructureComponent:
    """Get/create infrastructure_components row used for install logs/state."""
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == GPU_OPERATOR_COMPONENT_NAME
    ).first()
    if component:
        return component

    component = models.InfrastructureComponent(
        name=GPU_OPERATOR_COMPONENT_NAME,
        version="local",
        description="NVIDIA GPU Operator",
        status="uninstalled",
        namespace=GPU_OPERATOR_NAMESPACE,
    )
    db.add(component)
    db.commit()
    db.refresh(component)
    return component


def get_gpu_operator_config(db: Session) -> Dict[str, Any]:
    """Return persisted GPU Operator MIG configuration."""
    config = _get_or_create_gpu_operator_config(db)
    per_node_overrides = _parse_per_node_overrides(config.per_node_overrides_json)
    return {
        "mig_manager_enabled": bool(config.mig_manager_enabled),
        "mig_strategy": config.mig_strategy or "single",
        "per_node_overrides": per_node_overrides,
    }


def get_gpu_operator_values_yaml() -> Dict[str, str]:
    """Return GPU Operator chart values.yaml content."""
    values_file = _gpu_operator_dir() / "values.yaml"
    if not values_file.exists():
        raise FileNotFoundError(f"values.yaml not found at {values_file}")
    return {"values_yaml": values_file.read_text(encoding="utf-8")}


def update_gpu_operator_values_yaml(values_yaml: str) -> Dict[str, Any]:
    """Update GPU Operator chart values.yaml after basic YAML validation."""
    yaml.safe_load(values_yaml)
    values_file = _gpu_operator_dir() / "values.yaml"
    values_file.write_text(values_yaml, encoding="utf-8")
    return {"success": True, "message": "GPU Operator values.yaml updated successfully"}


def update_gpu_operator_config(db: Session, config_data: Dict[str, Any]) -> Dict[str, Any]:
    """Persist GPU Operator MIG configuration."""
    config = _get_or_create_gpu_operator_config(db)
    config.mig_manager_enabled = bool(config_data.get("mig_manager_enabled", True))
    config.mig_strategy = config_data.get("mig_strategy", "single")
    config.per_node_overrides_json = json.dumps(config_data.get("per_node_overrides", []))

    db.add(config)
    db.commit()
    db.refresh(config)
    return get_gpu_operator_config(db)


def _build_mig_parted_config_yaml(per_node_overrides: List[Dict[str, Any]]) -> str:
    """
    Build MIG-parted config YAML content from saved per-node overrides.
    Profile names are referenced by node labels nvidia.com/mig.config=<profile_name>.
    """
    profile_entries: Dict[str, List[Dict[str, Any]]] = {}
    for item in per_node_overrides:
        profile_name = item["mig_profile"]
        mig_devices = item.get("mig_devices") or {}

        profile_config: Dict[str, Any] = {
            "devices": "all",
            "mig-enabled": True,
        }
        if mig_devices:
            profile_config["mig-devices"] = mig_devices

        profile_entries[profile_name] = [profile_config]

    doc = {"version": "v1", "mig-configs": profile_entries}
    return yaml.safe_dump(doc, sort_keys=False)


def _build_helm_mig_overrides(config_data: Dict[str, Any]) -> Dict[str, Any]:
    """Build Helm values overrides for MIG manager strategy and config map."""
    per_node_overrides = config_data.get("per_node_overrides", [])
    overrides: Dict[str, Any] = {
        "mig": {
            "strategy": config_data.get("mig_strategy", "single"),
        },
        "migManager": {
            "enabled": bool(config_data.get("mig_manager_enabled", True)),
        },
    }

    if per_node_overrides:
        overrides["migManager"]["config"] = {
            "create": True,
            "name": "custom-mig-parted-config",
            "data": {
                "config.yaml": _build_mig_parted_config_yaml(per_node_overrides),
            },
        }

    return overrides


def _apply_per_node_mig_labels(db: Session, per_node_overrides: List[Dict[str, Any]]) -> Tuple[bool, str]:
    """Apply per-node MIG profile labels used by MIG Manager."""
    if not per_node_overrides:
        return True, ""

    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        return False, "No cluster connected"

    api_client = _create_api_client(cluster_info)
    v1 = client.CoreV1Api(api_client)
    errors: List[str] = []

    for item in per_node_overrides:
        node_name = item["node_selector"]
        mig_profile = item["mig_profile"]
        patch_body = {
            "metadata": {
                "labels": {
                    MIG_CONFIG_LABEL_KEY: mig_profile,
                }
            }
        }
        try:
            v1.patch_node(node_name, patch_body)
        except Exception as e:
            errors.append(f"{node_name}: {str(e)}")

    if errors:
        return False, "; ".join(errors)
    return True, ""


def _is_mig_query_pod(pod: client.V1Pod) -> bool:
    """Return True if pod is likely suitable for nvidia-smi MIG capability queries."""
    name = (pod.metadata.name or "").lower()
    labels = pod.metadata.labels or {}
    label_text = " ".join(f"{k}={v}".lower() for k, v in labels.items())
    has_marker = any(marker in name for marker in ["mig-manager", "device-plugin", "nvidia"]) or any(
        marker in label_text for marker in ["mig-manager", "device-plugin", "nvidia"]
    )
    return has_marker and (pod.status.phase or "").lower() == "running"


def _pick_container_name(pod: client.V1Pod) -> Optional[str]:
    """Pick best container for executing nvidia-smi command."""
    containers = pod.spec.containers or []
    if not containers:
        return None
    for c in containers:
        name = (c.name or "").lower()
        if any(marker in name for marker in ["nvidia", "mig", "device-plugin", "driver"]):
            return c.name
    return containers[0].name


def _extract_profiles_from_text(output: str) -> List[str]:
    profiles = set()
    for match in MIG_PROFILE_REGEX.findall(output or ""):
        profiles.add(match.lower())
    return sorted(profiles)


def _extract_gpu_product(output: str) -> Optional[str]:
    if not output:
        return None
    first_line = output.splitlines()[0].strip() if output.splitlines() else ""
    if "GPU" in first_line and ":" in first_line:
        maybe = first_line.split(":", 1)[1].strip()
        if "(UUID:" in maybe:
            maybe = maybe.split("(UUID:", 1)[0].strip()
        return maybe or None
    return first_line or None


def _exec_in_pod(v1: client.CoreV1Api, pod_name: str, container_name: str) -> Tuple[bool, str]:
    cmd = [
        "sh",
        "-lc",
        "nvidia-smi -L 2>/dev/null || true; nvidia-smi mig -lgip 2>/dev/null || true",
    ]
    try:
        out = stream(
            v1.connect_get_namespaced_pod_exec,
            pod_name,
            GPU_OPERATOR_NAMESPACE,
            container=container_name,
            command=cmd,
            stderr=True,
            stdin=False,
            stdout=True,
            tty=False,
        )
        return True, out or ""
    except Exception as e:
        return False, str(e)


def get_gpu_mig_capabilities(db: Session) -> Dict[str, Any]:
    """
    Detect supported MIG profiles per node by exec-ing into existing GPU operator pods.
    Returns partial results if some pods are not queryable.
    """
    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        return {
            "available": False,
            "nodes": [],
            "errors": ["No cluster connected"],
        }

    api_client = _create_api_client(cluster_info)
    v1 = client.CoreV1Api(api_client)
    try:
        pods = v1.list_namespaced_pod(namespace=GPU_OPERATOR_NAMESPACE)
    except Exception as e:
        return {
            "available": False,
            "nodes": [],
            "errors": [f"Failed to list gpu-operator pods: {str(e)}"],
        }

    candidate_pods = [p for p in (pods.items or []) if _is_mig_query_pod(p)]
    if not candidate_pods:
        return {
            "available": False,
            "nodes": [],
            "errors": ["No running GPU operator pods found for MIG capability queries"],
        }

    node_results: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    for pod in candidate_pods:
        pod_name = pod.metadata.name or ""
        node_name = (pod.spec.node_name or "").strip()
        if not node_name:
            errors.append(f"{pod_name}: missing node assignment")
            continue

        container_name = _pick_container_name(pod)
        if not container_name:
            errors.append(f"{pod_name}: no container available for exec")
            continue

        ok, output = _exec_in_pod(v1, pod_name, container_name)
        if not ok:
            errors.append(f"{pod_name}: exec failed: {output}")
            node_results.setdefault(node_name, {
                "node_name": node_name,
                "gpu_product": None,
                "supported_profiles": [],
                "source_pod": pod_name,
                "error": output,
            })
            continue

        profiles = _extract_profiles_from_text(output)
        gpu_product = _extract_gpu_product(output)
        existing = node_results.get(node_name)
        if existing:
            merged_profiles = sorted(set(existing.get("supported_profiles", [])) | set(profiles))
            existing["supported_profiles"] = merged_profiles
            if not existing.get("gpu_product") and gpu_product:
                existing["gpu_product"] = gpu_product
            continue

        node_results[node_name] = {
            "node_name": node_name,
            "gpu_product": gpu_product,
            "supported_profiles": profiles,
            "source_pod": pod_name,
        }
        if not profiles:
            node_results[node_name]["error"] = "No MIG profile capabilities found in command output"

    nodes = sorted(node_results.values(), key=lambda n: n["node_name"])
    available = any(len(n.get("supported_profiles", [])) > 0 for n in nodes)
    return {
        "available": available,
        "nodes": nodes,
        "errors": errors,
    }


def get_gpu_operator_status(db: Session) -> Dict[str, Any]:
    """
    Get GPU Operator status by querying the Kubernetes cluster directly.

    Returns a dict with:
        installed: bool
        status: "green" | "yellow" | "red"
        message: str
        pods: list of pod info dicts
        chart_available: bool  (whether the .tgz chart is present on disk)
    """
    chart_available = _find_chart_file() is not None

    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        return {
            "installed": False,
            "status": "red",
            "message": "No cluster connected",
            "pods": [],
            "chart_available": chart_available,
        }

    api_client = _create_api_client(cluster_info)
    v1 = client.CoreV1Api(api_client)

    # Try to list all pods in the gpu-operator namespace
    try:
        pods = v1.list_namespaced_pod(namespace=GPU_OPERATOR_NAMESPACE)
    except ApiException as e:
        if e.status == 404 or e.status == 403:
            return {
                "installed": False,
                "status": "red",
                "message": "Namespace not found or access denied",
                "pods": [],
                "chart_available": chart_available,
            }
        return {
            "installed": False,
            "status": "red",
            "message": f"Error querying cluster: {e.reason}",
            "pods": [],
            "chart_available": chart_available,
        }
    except Exception as e:
        return {
            "installed": False,
            "status": "red",
            "message": f"Error: {str(e)}",
            "pods": [],
            "chart_available": chart_available,
        }

    if not pods.items:
        return {
            "installed": False,
            "status": "red",
            "message": "Not installed",
            "pods": [],
            "chart_available": chart_available,
        }

    # Build pod info and calculate aggregate status
    pods_info = []
    total_pods = len(pods.items)
    ready_pods = 0
    running_pods = 0
    pending_pods = 0
    failed_pods = 0

    for pod in pods.items:
        phase = (pod.status.phase or "Unknown").lower()
        ready = False

        if pod.status.conditions:
            for condition in pod.status.conditions:
                if condition.type == "Ready" and condition.status == "True":
                    ready = True
                    break

        ready_containers = 0
        total_containers = len(pod.spec.containers) if pod.spec.containers else 0
        if pod.status.container_statuses:
            for cs in pod.status.container_statuses:
                if cs.ready:
                    ready_containers += 1

        restarts = sum(
            cs.restart_count for cs in (pod.status.container_statuses or [])
        )

        # Calculate age
        creation_time = pod.metadata.creation_timestamp
        if creation_time:
            age_delta = datetime.utcnow().replace(tzinfo=creation_time.tzinfo) - creation_time
            if age_delta.days > 0:
                age = f"{age_delta.days}d"
            elif age_delta.seconds >= 3600:
                age = f"{age_delta.seconds // 3600}h"
            elif age_delta.seconds >= 60:
                age = f"{age_delta.seconds // 60}m"
            else:
                age = f"{age_delta.seconds}s"
        else:
            age = "Unknown"

        pods_info.append({
            "name": pod.metadata.name,
            "phase": phase,
            "ready": ready,
            "ready_containers": f"{ready_containers}/{total_containers}",
            "restarts": restarts,
            "age": age,
            "namespace": pod.metadata.namespace,
        })

        if phase == "running":
            running_pods += 1
            if ready:
                ready_pods += 1
        elif phase == "pending":
            pending_pods += 1
        elif phase in ("failed", "error"):
            failed_pods += 1

    # Determine overall status
    if total_pods == 0:
        status = "red"
        message = "No pods found"
    elif failed_pods > 0:
        status = "red"
        message = f"{failed_pods} pod(s) failed"
    elif pending_pods > 0 or ready_pods < running_pods:
        status = "yellow"
        message = f"{ready_pods}/{total_pods} pods ready"
    elif ready_pods == total_pods:
        status = "green"
        message = f"All {total_pods} pod(s) running and healthy"
    else:
        status = "yellow"
        message = f"{ready_pods}/{total_pods} pods ready"

    return {
        "installed": True,
        "status": status,
        "message": message,
        "pods": pods_info,
        "pod_counts": {
            "total": total_pods,
            "ready": ready_pods,
            "running": running_pods,
            "pending": pending_pods,
            "failed": failed_pods,
        },
        "chart_available": chart_available,
    }


GPU_RESOURCE_PREFIXES = ("nvidia.com/gpu", "nvidia.com/mig-", "amd.com/gpu")


def get_available_gpu_resources(db: Session) -> Dict[str, Any]:
    """
    Query cluster nodes for GPU resources registered by the device plugin.
    Returns resources found in node.status.allocatable matching nvidia.com/* or amd.com/gpu.
    """
    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        return {"available": False, "resources": [], "error": "No cluster connected"}

    api_client = _create_api_client(cluster_info)
    v1 = client.CoreV1Api(api_client)

    try:
        nodes = v1.list_node()
    except ApiException as e:
        return {"available": False, "resources": [], "error": f"Error querying nodes: {e.reason}"}
    except Exception as e:
        return {"available": False, "resources": [], "error": str(e)}

    resource_map: Dict[str, Dict[str, Any]] = {}

    for node in nodes.items:
        allocatable = node.status.allocatable or {}
        node_name = node.metadata.name
        for key, value in allocatable.items():
            if any(key.startswith(prefix) or key == prefix for prefix in GPU_RESOURCE_PREFIXES):
                count = int(value) if value.isdigit() else 0
                if count <= 0:
                    continue
                if key not in resource_map:
                    resource_map[key] = {"resource": key, "allocatable": 0, "nodes": []}
                resource_map[key]["allocatable"] += count
                resource_map[key]["nodes"].append(node_name)

    resources = sorted(resource_map.values(), key=lambda r: r["resource"])
    return {"available": len(resources) > 0, "resources": resources}


def install_gpu_operator(db: Session, variables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """
    Install the NVIDIA GPU Operator via Helm.

    Requires:
        - A connected cluster
        - A gpu-operator*.tgz chart file in gpu-operator/ under WEAVERAI_CATALOG_ROOT

    Returns dict with success and message.
    """
    component = _get_or_create_gpu_operator_component(db)
    component.installation_state = "installing"
    component.installation_progress = 10
    component.installation_started_at = datetime.utcnow()
    component.installation_completed_at = None
    component.installation_error = None
    component.installation_logs = "Starting GPU Operator installation...\n"
    db.add(component)
    db.commit()

    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        component.installation_state = "failed"
        component.installation_progress = 100
        component.installation_completed_at = datetime.utcnow()
        component.installation_error = "No cluster connected"
        component.installation_logs = (component.installation_logs or "") + "\nNo cluster connected"
        db.add(component)
        db.commit()
        return {"success": False, "message": "No cluster connected"}

    chart_file = _find_chart_file()
    if not chart_file:
        msg = (
            "GPU Operator chart (.tgz) not found. "
            "Please place the chart file (e.g. gpu-operator-v24.9.2.tgz) "
            f"in {_gpu_operator_dir()}"
        )
        component.installation_state = "failed"
        component.installation_progress = 100
        component.installation_completed_at = datetime.utcnow()
        component.installation_error = msg
        component.installation_logs = (component.installation_logs or "") + f"\n{msg}"
        db.add(component)
        db.commit()
        return {
            "success": False,
            "message": msg,
        }

    values_file = _gpu_operator_dir() / "values.yaml"

    cmd = [
        "upgrade", "--install",
        GPU_OPERATOR_RELEASE,
        str(chart_file),
        "-n", GPU_OPERATOR_NAMESPACE,
        "--create-namespace",
    ]

    if values_file.exists():
        cmd.extend(["-f", str(values_file)])

    cmd.append("--wait")

    logger.info(f"Installing GPU Operator: helm {' '.join(cmd)}")
    component.installation_logs = (component.installation_logs or "") + f"\n$ helm {' '.join(cmd)}\n"
    db.add(component)
    db.commit()

    success, output = _run_helm_command(
        cmd,
        cluster_info["api_url"],
        cluster_info["token"],
        cwd=str(_gpu_operator_dir()),
    )
    component.installation_logs = (component.installation_logs or "") + output

    if not success:
        logger.error(f"GPU Operator install failed: {output}")
        component.installation_state = "failed"
        component.installation_progress = 100
        component.installation_completed_at = datetime.utcnow()
        component.installation_error = output[:2000]
        db.add(component)
        db.commit()
        return {"success": False, "message": f"Helm install failed: {output}"}

    logger.info("GPU Operator installed successfully")
    component.status = "installed"
    component.namespace = GPU_OPERATOR_NAMESPACE
    component.installed_at = datetime.utcnow()
    component.installation_state = "completed"
    component.installation_progress = 100
    component.installation_completed_at = datetime.utcnow()
    component.installation_error = None
    db.add(component)
    db.commit()
    return {"success": True, "message": "NVIDIA GPU Operator installed successfully"}


def apply_gpu_operator_config(db: Session) -> Dict[str, Any]:
    """
    Apply persisted GPU Operator config via helm upgrade --install.
    Uses saved MIG settings and per-node overrides.
    """
    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        return {"success": False, "message": "No cluster connected"}

    chart_file = _find_chart_file()
    if not chart_file:
        return {
            "success": False,
            "message": (
                "GPU Operator chart (.tgz) not found. "
                "Please place the chart file (e.g. gpu-operator-v24.9.2.tgz) "
                f"in {_gpu_operator_dir()}"
            ),
        }

    config_data = get_gpu_operator_config(db)
    overrides = _build_helm_mig_overrides(config_data)
    values_file = _gpu_operator_dir() / "values.yaml"
    override_path = None

    try:
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", prefix="gpu-operator-overrides-", delete=False) as tmp:
            yaml.safe_dump(overrides, tmp, sort_keys=False)
            override_path = tmp.name

        cmd = [
            "upgrade", "--install",
            GPU_OPERATOR_RELEASE,
            str(chart_file),
            "-n", GPU_OPERATOR_NAMESPACE,
            "--create-namespace",
        ]

        if values_file.exists():
            cmd.extend(["-f", str(values_file)])
        cmd.extend(["-f", str(override_path)])
        cmd.append("--wait")

        logger.info(f"Applying GPU Operator config: helm {' '.join(cmd)}")
        success, output = _run_helm_command(
            cmd,
            cluster_info["api_url"],
            cluster_info["token"],
            cwd=str(_gpu_operator_dir()),
        )
        if not success:
            logger.error(f"GPU Operator apply failed: {output}")
            return {"success": False, "message": f"Helm apply failed: {output}"}

        labels_ok, labels_error = _apply_per_node_mig_labels(
            db, config_data.get("per_node_overrides", [])
        )
        if not labels_ok:
            return {
                "success": False,
                "message": (
                    "Helm upgrade succeeded, but failed to apply per-node MIG labels: "
                    f"{labels_error}"
                ),
            }

        return {"success": True, "message": "GPU Operator MIG configuration applied successfully"}
    finally:
        if override_path and os.path.exists(override_path):
            try:
                os.unlink(override_path)
            except Exception:
                pass


def uninstall_gpu_operator(db: Session) -> Dict[str, Any]:
    """
    Uninstall the NVIDIA GPU Operator via Helm.

    Returns dict with success and message.
    """
    component = _get_or_create_gpu_operator_component(db)
    component.uninstall_started_at = datetime.utcnow()
    component.uninstall_completed_at = None
    component.uninstall_error = None
    component.uninstall_logs = "Starting GPU Operator uninstall...\n"
    db.add(component)
    db.commit()

    cluster_info = _get_cluster_info(db)
    if not cluster_info:
        component.uninstall_completed_at = datetime.utcnow()
        component.uninstall_error = "No cluster connected"
        component.uninstall_logs = (component.uninstall_logs or "") + "\nNo cluster connected"
        db.add(component)
        db.commit()
        return {"success": False, "message": "No cluster connected"}

    cmd = [
        "uninstall",
        GPU_OPERATOR_RELEASE,
        "-n", GPU_OPERATOR_NAMESPACE,
    ]

    logger.info(f"Uninstalling GPU Operator: helm {' '.join(cmd)}")
    component.uninstall_logs = (component.uninstall_logs or "") + f"\n$ helm {' '.join(cmd)}\n"
    db.add(component)
    db.commit()

    success, output = _run_helm_command(
        cmd,
        cluster_info["api_url"],
        cluster_info["token"],
    )
    component.uninstall_logs = (component.uninstall_logs or "") + output
    component.uninstall_completed_at = datetime.utcnow()

    if not success:
        logger.error(f"GPU Operator uninstall failed: {output}")
        component.uninstall_error = output[:2000]
        db.add(component)
        db.commit()
        return {"success": False, "message": f"Helm uninstall failed: {output}"}

    logger.info("GPU Operator uninstalled successfully")
    component.status = "uninstalled"
    component.installed_at = None
    component.installation_state = None
    component.installation_progress = 0
    component.installation_error = None
    db.add(component)
    db.commit()
    return {"success": True, "message": "NVIDIA GPU Operator uninstalled successfully"}
