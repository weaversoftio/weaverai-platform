from app.k8s_tls import K8S_VERIFY_SSL
from kubernetes import client, config
from kubernetes.client.rest import ApiException
from urllib3.exceptions import MaxRetryError, NewConnectionError
import requests
import os
from typing import Tuple, Optional, Dict, Any, List
from sqlalchemy.orm import Session
from app import models
from app.services.platform_settings_service import get_default_namespace
from datetime import datetime, timedelta
import re

_INCLUSTER_API_URL = "https://kubernetes.default.svc"
_SA_TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/token"


def _read_incluster_service_account_token() -> Optional[str]:
    try:
        with open(_SA_TOKEN_PATH, encoding="utf-8") as f:
            token = f.read().strip()
            return token or None
    except OSError:
        return None


def _is_incluster_api_url(api_url: str) -> bool:
    host = (api_url or "").rstrip("/").lower()
    return host == _INCLUSTER_API_URL or "kubernetes.default" in host


def sync_incluster_cluster_credentials(db: Session) -> bool:
    """
    When the platform runs inside the same cluster it manages, refresh the connected
    cluster token from the mounted service account (short-lived projected tokens).
    """
    token = _read_incluster_service_account_token()
    if not token:
        return False

    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        return False
    if not _is_incluster_api_url(cluster.api_url):
        return False

    cluster.api_url = _INCLUSTER_API_URL
    cluster.token = token
    db.commit()
    return True


def seed_incluster_cluster(db: Session) -> bool:
    """
    Auto-register the cluster the platform runs inside, so first-login users skip the
    "Add cluster" wizard. Gated by WEAVERAI_AUTO_REGISTER_CLUSTER=true (set by the installer).

    Uses the mounted service-account token + the in-cluster API URL; get_current_cluster_info()
    re-reads a fresh token for that URL on every call, so the stored token never goes stale.
    Idempotent: no-op if a cluster is already connected or the SA token is unavailable.
    """
    if os.getenv("WEAVERAI_AUTO_REGISTER_CLUSTER", "false").strip().lower() != "true":
        return False

    if db.query(models.Cluster).filter(models.Cluster.is_connected == True).first():
        return False

    token = _read_incluster_service_account_token()
    if not token:
        return False

    name = (os.getenv("WEAVERAI_CLUSTER_NAME", "") or "").strip() or "local-cluster"

    existing = db.query(models.Cluster).filter(models.Cluster.name == name).first()
    if existing:
        existing.is_connected = True
        existing.wizard_completed = True
        if _is_incluster_api_url(existing.api_url):
            existing.token = token
        db.commit()
        return True

    cluster = models.Cluster(
        name=name,
        api_url=_INCLUSTER_API_URL,
        token=token,
        is_connected=True,
        wizard_completed=True,
    )
    db.add(cluster)
    db.commit()
    return True


def test_cluster_connection(api_url: str, token: str) -> Tuple[bool, str]:
    """
    Test connection to Kubernetes cluster using the provided API URL and token.
    
    Returns:
        Tuple[bool, str]: (success, message)
    """
    try:
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = api_url.rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = token
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        # Create API client
        api_client = client.ApiClient(configuration)
        v1 = client.CoreV1Api(api_client)
        
        # Test connection by getting cluster version or listing namespaces
        try:
            # Try to get cluster version first (lightweight check)
            version_api = client.VersionApi(api_client)
            version = version_api.get_code()
            return True, f"Connected successfully. Cluster version: {version.git_version}"
        except ApiException as e:
            # If version check fails, try listing namespaces
            try:
                namespaces = v1.list_namespace(limit=1)
                return True, "Connected successfully"
            except ApiException as api_err:
                error_msg = api_err.reason or str(api_err)
                return False, f"Connection failed: {error_msg}"
        except Exception as e:
            return False, f"Connection error: {str(e)}"
            
    except MaxRetryError as e:
        return False, f"Connection error: Unable to reach cluster at {api_url}"
    except NewConnectionError as e:
        return False, f"Connection error: Unable to establish connection to {api_url}"
    except requests.exceptions.SSLError as e:
        return False, f"SSL error: {str(e)}"
    except Exception as e:
        return False, f"Unexpected error: {str(e)}"


def get_current_cluster_info(db: Session) -> Optional[Dict[str, str]]:
    """
    Get the currently connected cluster information.
    
    Args:
        db: Database session
    
    Returns:
        Dictionary with api_url and token, or None if no cluster connected
    """
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        return None

    api_url = cluster.api_url
    token = cluster.token
    if _is_incluster_api_url(api_url):
        mounted = _read_incluster_service_account_token()
        if mounted:
            token = mounted
            api_url = _INCLUSTER_API_URL

    return {
        "api_url": api_url,
        "token": token,
    }


def parse_quantity(quantity: str) -> float:
    """
    Parse Kubernetes quantity string to float value.
    
    Args:
        quantity: Kubernetes quantity string (e.g., "100m", "1Gi", "500Mi")
    
    Returns:
        Float value in base units (CPU in cores, memory in bytes)
    """
    if not quantity:
        return 0.0
    
    # Remove whitespace
    quantity = quantity.strip()
    
    # CPU units: m (millicores), no unit (cores)
    if quantity.endswith('m'):
        return float(quantity[:-1]) / 1000.0
    
    # Memory units
    memory_multipliers = {
        'Ki': 1024,
        'Mi': 1024 ** 2,
        'Gi': 1024 ** 3,
        'Ti': 1024 ** 4,
        'Pi': 1024 ** 5,
        'Ei': 1024 ** 6,
        'K': 1000,
        'M': 1000 ** 2,
        'G': 1000 ** 3,
        'T': 1000 ** 4,
        'P': 1000 ** 5,
        'E': 1000 ** 6,
    }
    
    for unit, multiplier in memory_multipliers.items():
        if quantity.endswith(unit):
            return float(quantity[:-len(unit)]) * multiplier
    
    # No unit - assume bytes for memory, cores for CPU
    try:
        return float(quantity)
    except ValueError:
        return 0.0


def get_cluster_overview(db: Session, include_slow: bool = True) -> Dict[str, Any]:
    """
    Get comprehensive cluster overview including metrics, resources, and components.
    
    Args:
        db: Database session
    
    Returns:
        Dictionary with cluster overview data
    """
    # Get current cluster
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise ValueError("No cluster connected")

    # get_current_cluster_info() re-reads a fresh mounted service-account token when this
    # is the in-cluster connection, so a stale DB-cached token (from before a pod restart
    # rotated it) doesn't 401 against the Kubernetes API.
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise ValueError("No cluster connected")

    # Configure Kubernetes client
    # Keep overview responsive: prefer partial data over long waits.
    k8s_timeout_seconds = int(os.getenv("WEAVERAI_CLUSTER_OVERVIEW_K8S_TIMEOUT_SECONDS", "1"))
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    # Ensure urllib3/REST client uses a hard timeout (best-effort; depends on kubernetes client version).
    if hasattr(configuration, "timeout"):
        configuration.timeout = k8s_timeout_seconds
    
    api_client = client.ApiClient(configuration)
    v1 = client.CoreV1Api(api_client)
    version_api = client.VersionApi(api_client)
    
    # Get cluster version
    version = None
    try:
        version_info = version_api.get_code(_request_timeout=k8s_timeout_seconds)
        version = version_info.git_version
    except:
        pass
    
    # Get nodes
    node_count = 0
    total_cpu_capacity = 0.0
    total_memory_capacity = 0.0
    total_cpu_allocatable = 0.0
    total_memory_allocatable = 0.0
    node_resources = []
    try:
        nodes = v1.list_node(
            timeout_seconds=k8s_timeout_seconds,
            _request_timeout=k8s_timeout_seconds,
        )
        node_count = len(nodes.items)
    
        # Calculate node resources
        for node in nodes.items:
            # Capacity
            if 'cpu' in node.status.capacity:
                total_cpu_capacity += parse_quantity(node.status.capacity['cpu'])
            if 'memory' in node.status.capacity:
                total_memory_capacity += parse_quantity(node.status.capacity['memory'])

            # Allocatable
            if 'cpu' in node.status.allocatable:
                total_cpu_allocatable += parse_quantity(node.status.allocatable['cpu'])
            if 'memory' in node.status.allocatable:
                total_memory_allocatable += parse_quantity(node.status.allocatable['memory'])

            node_resources.append(
                {
                    "name": node.metadata.name,
                    "cpu": {
                        "capacity": parse_quantity(node.status.capacity.get("cpu", "0")),
                        "allocatable": parse_quantity(node.status.allocatable.get("cpu", "0")),
                    },
                    "memory": {
                        "capacity": parse_quantity(node.status.capacity.get("memory", "0")),
                        "allocatable": parse_quantity(node.status.allocatable.get("memory", "0")),
                    },
                }
            )
    except Exception:
        # Return partial/zero metrics if the cluster API is too slow/unreachable.
        node_count = 0
        node_resources = []
    
    # Get all pods across all namespaces
    total_cpu_requests = 0.0
    total_cpu_limits = 0.0
    total_memory_requests = 0.0
    total_memory_limits = 0.0
    try:
        pods = v1.list_pod_for_all_namespaces(
            timeout_seconds=k8s_timeout_seconds,
            _request_timeout=k8s_timeout_seconds,
        )
    except Exception:
        pods = type("Pods", (), {"items": []})()

    pod_counts = {
        'total': len(pods.items),
        'running': 0,
        'pending': 0,
        'failed': 0,
        'succeeded': 0
    }
    
    # Aggregate resource requests and limits from pods
    for pod in pods.items:
        # Count pods by status
        phase = pod.status.phase.lower() if pod.status.phase else 'unknown'
        if phase == 'running':
            pod_counts['running'] += 1
        elif phase == 'pending':
            pod_counts['pending'] += 1
        elif phase == 'failed':
            pod_counts['failed'] += 1
        elif phase == 'succeeded':
            pod_counts['succeeded'] += 1

        # Aggregate resources from containers
        if pod.spec.containers:
            for container in pod.spec.containers:
                if container.resources:
                    # Requests
                    if container.resources.requests:
                        if 'cpu' in container.resources.requests:
                            total_cpu_requests += parse_quantity(container.resources.requests['cpu'])
                        if 'memory' in container.resources.requests:
                            total_memory_requests += parse_quantity(container.resources.requests['memory'])

                    # Limits
                    if container.resources.limits:
                        if 'cpu' in container.resources.limits:
                            total_cpu_limits += parse_quantity(container.resources.limits['cpu'])
                        if 'memory' in container.resources.limits:
                            total_memory_limits += parse_quantity(container.resources.limits['memory'])
    
    # Get namespaces
    namespace_count = 0
    try:
        namespaces = v1.list_namespace(
            timeout_seconds=k8s_timeout_seconds,
            _request_timeout=k8s_timeout_seconds,
        )
        namespace_count = len(namespaces.items)
    except Exception:
        namespace_count = 0
    
    # Get installed components (common-bs components)
    #
    # NOTE: `component_service.get_installed_components()` calls Kubernetes for *every*
    # component discovered from the filesystem, which can make cluster overview hang
    # during slow/unreachable API calls.
    #
    # Instead, use installation state stored in the DB (written by installation jobs).
    # This keeps the overview endpoint responsive.
    components = []
    try:
        installed_from_db = (
            db.query(models.InfrastructureComponent)
            .filter(models.InfrastructureComponent.installation_state == "completed")
            .order_by(models.InfrastructureComponent.name.asc())
            .all()
        )
        for comp in installed_from_db:
            components.append(
                {
                    "name": comp.name,
                    "version": comp.version,
                    "description": comp.description,
                    "status": "installed",
                    "installed_at": comp.installation_completed_at or comp.installed_at,
                    "created_at": comp.created_at,
                    "installation_state": comp.installation_state,
                }
            )
    except Exception:
        components = []
    
    infrastructure_components = []
    operators: List[Dict[str, Any]] = []
    if include_slow:
        # Get infrastructure components status
        # Only Gateway-Fabric, mayastor, and MetalLB are infrastructure components
        infra_timeout_seconds = max(1, min(k8s_timeout_seconds, 1))
        default_ns = get_default_namespace(db)
        gateway_fabric_status = get_infrastructure_component_status(
            api_client, "Gateway-Fabric", namespace=default_ns, timeout_seconds=infra_timeout_seconds
        )
        infrastructure_components.append({
            "name": "Gateway-Fabric",
            **gateway_fabric_status
        })

        mayastor_status = get_infrastructure_component_status(
            api_client, "mayastor", namespace=default_ns, timeout_seconds=infra_timeout_seconds
        )
        infrastructure_components.append({
            "name": "mayastor",
            **mayastor_status
        })

        metallb_status = get_infrastructure_component_status(
            api_client, "MetalLB", namespace=default_ns, timeout_seconds=infra_timeout_seconds
        )
        infrastructure_components.append({
            "name": "MetalLB",
            **metallb_status
        })
    
    return {
        'cluster_info': {
            'id': cluster.id,
            'name': cluster.name,
            'api_url': cluster.api_url,
            'is_connected': cluster.is_connected,
            'created_at': cluster.created_at,
            'version': version
        },
        'metrics': {
            'node_count': node_count,
            'pod_counts': pod_counts,
            'namespace_count': namespace_count
        },
        'resources': {
            'cpu': {
                'requests': total_cpu_requests,
                'limits': total_cpu_limits,
                'capacity': total_cpu_capacity,
                'allocatable': total_cpu_allocatable
            },
            'memory': {
                'requests': total_memory_requests,
                'limits': total_memory_limits,
                'capacity': total_memory_capacity,
                'allocatable': total_memory_allocatable
            }
        },
        'node_resources': node_resources,
        'components': components,
        'infrastructure_components': infrastructure_components,
        'operators': operators
    }


def get_cluster_overview_fast(db: Session) -> Dict[str, Any]:
    """
    Fast overview section: DB-only snapshot.
    Avoids Kubernetes API calls so the page can render immediately.
    """
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise ValueError("No cluster connected")

    components = []
    try:
        installed_from_db = (
            db.query(models.InfrastructureComponent)
            .filter(models.InfrastructureComponent.installation_state == "completed")
            .order_by(models.InfrastructureComponent.name.asc())
            .all()
        )
        for comp in installed_from_db:
            components.append(
                {
                    "name": comp.name,
                    "version": comp.version,
                    "description": comp.description,
                    "status": "installed",
                    "installed_at": comp.installation_completed_at or comp.installed_at,
                    "created_at": comp.created_at,
                    "installation_state": comp.installation_state,
                }
            )
    except Exception:
        components = []

    return {
        "cluster_info": {
            "id": cluster.id,
            "name": cluster.name,
            "api_url": cluster.api_url,
            "is_connected": cluster.is_connected,
            "created_at": cluster.created_at,
            "version": None,
        },
        "metrics": {
            "node_count": 0,
            "pod_counts": {
                "total": 0,
                "running": 0,
                "pending": 0,
                "failed": 0,
                "succeeded": 0,
            },
            "namespace_count": 0,
        },
        "resources": {
            "cpu": {"requests": 0.0, "limits": 0.0, "capacity": 0.0, "allocatable": 0.0},
            "memory": {"requests": 0.0, "limits": 0.0, "capacity": 0.0, "allocatable": 0.0},
        },
        "node_resources": [],
        "components": components,
        "infrastructure_components": [],
        "operators": [],
    }


def get_cluster_overview_slow(db: Session) -> Dict[str, Any]:
    """Slow overview section: full Kubernetes-backed metrics and infra health."""
    return get_cluster_overview(db, include_slow=True)


def _match_pods_slow(v1, apps_v1, namespace: str, component_name: str) -> list:
    """Full-namespace scan with the legacy multi-strategy matching."""
    pods = v1.list_namespaced_pod(namespace=namespace)
            
    # Find Helm releases that match this component
    # Helm stores releases as secrets with label 'owner=helm'
    helm_release_names = set()
    try:
        secrets = v1.list_namespaced_secret(namespace=namespace, label_selector="owner=helm")
        component_lower = component_name.lower()
        for secret in secrets.items:
            secret_name = secret.metadata.name
            secret_name_lower = secret_name.lower()
            # Helm release secrets are named like 'sh.helm.release.v1.<release-name>.<version>'
            # Extract release name from secret name
            if secret_name_lower.startswith("sh.helm.release.v1."):
                # Format: sh.helm.release.v1.<release-name>.<version>
                # Remove prefix 'sh.helm.release.v1.' and suffix '.<version>'
                prefix = "sh.helm.release.v1."
                if secret_name.startswith(prefix):
                    remaining = secret_name[len(prefix):]
                    # Find the last dot (which separates release name from version)
                    last_dot_idx = remaining.rfind(".")
                    if last_dot_idx > 0:
                        release_name = remaining[:last_dot_idx]
                        release_lower = release_name.lower()
                        # Match if release name equals component name or starts with component name
                        if release_lower == component_lower or release_lower.startswith(component_lower + "-"):
                            helm_release_names.add(release_name)
                        # Also add component name as potential match if release contains it
                        elif component_lower in release_lower:
                            helm_release_names.add(release_name)
                            helm_release_names.add(component_name)  # Also add component name for label matching
    except:
        pass  # If we can't query secrets, continue with other matching methods
            
    # Also add component name itself as a potential release name (common case)
    helm_release_names.add(component_name)
            
    # Create lowercase version for case-insensitive matching
    helm_release_names_lower = {r.lower() for r in helm_release_names}
            
    # Get deployments and statefulsets that might belong to this component
    component_deployment_names = set()
    component_statefulset_names = set()
    try:
        deployments = apps_v1.list_namespaced_deployment(namespace=namespace)
        for deployment in deployments.items:
            dep_labels = deployment.metadata.labels or {}
            dep_name = deployment.metadata.name.lower()
            component_lower = component_name.lower()
                    
            # Match by name or labels
            dep_release = dep_labels.get("release", "").lower()
            dep_instance = dep_labels.get("app.kubernetes.io/instance", "").lower()
            if (dep_name == component_lower or
                dep_name.startswith(component_lower + "-") or
                dep_labels.get("app.kubernetes.io/name", "").lower() == component_lower or
                dep_instance == component_lower or
                dep_labels.get("app", "").lower() == component_lower or
                dep_release == component_lower or
                dep_release in helm_release_names_lower or
                dep_instance in helm_release_names_lower):
                component_deployment_names.add(deployment.metadata.name)
    except:
        pass
            
    try:
        statefulsets = apps_v1.list_namespaced_stateful_set(namespace=namespace)
        for statefulset in statefulsets.items:
            sts_labels = statefulset.metadata.labels or {}
            sts_name = statefulset.metadata.name.lower()
            component_lower = component_name.lower()
                    
            # Match by name or labels
            sts_release = sts_labels.get("release", "").lower()
            sts_instance = sts_labels.get("app.kubernetes.io/instance", "").lower()
            if (sts_name == component_lower or
                sts_name.startswith(component_lower + "-") or
                sts_labels.get("app.kubernetes.io/name", "").lower() == component_lower or
                sts_instance == component_lower or
                sts_labels.get("app", "").lower() == component_lower or
                sts_release == component_lower or
                sts_release in helm_release_names_lower or
                sts_instance in helm_release_names_lower):
                component_statefulset_names.add(statefulset.metadata.name)
    except:
        pass
            
    # Filter pods that belong to this component
    # Use multiple matching strategies for reliability
    component_pods = []
    component_lower = component_name.lower()
            
    for pod in pods.items:
        labels = pod.metadata.labels or {}
        pod_name = pod.metadata.name.lower()
        matched = False
                
        # Strategy 1: Match by Helm release labels
        pod_release = labels.get("release", "").lower()
        pod_instance = labels.get("app.kubernetes.io/instance", "").lower()
        pod_app_name = labels.get("app.kubernetes.io/name", "").lower()
                
        if (pod_release in helm_release_names_lower or
            pod_instance in helm_release_names_lower or
            pod_release == component_lower or
            pod_instance == component_lower):
            matched = True
                
        # Strategy 2: Match by owner references (most reliable)
        if not matched and pod.metadata.owner_references:
            for owner_ref in pod.metadata.owner_references:
                owner_name = owner_ref.name.lower()
                # Check if pod is owned by a deployment/statefulset/replicaset that belongs to component
                if owner_ref.kind in ["ReplicaSet", "StatefulSet"]:
                    # For ReplicaSet, check if it's owned by our deployment
                    if owner_ref.kind == "ReplicaSet":
                        try:
                            rs = apps_v1.read_namespaced_replica_set(owner_ref.name, namespace=namespace)
                            if rs.metadata.owner_references:
                                for rs_owner in rs.metadata.owner_references:
                                    if (rs_owner.kind == "Deployment" and 
                                        rs_owner.name in component_deployment_names):
                                        matched = True
                                        break
                        except:
                            pass
                    # For StatefulSet, check if it's in our list
                    elif owner_ref.name in component_statefulset_names:
                        matched = True
                # Direct ownership by deployment/statefulset
                elif owner_ref.kind == "Deployment" and owner_ref.name in component_deployment_names:
                    matched = True
                elif owner_ref.kind == "StatefulSet" and owner_ref.name in component_statefulset_names:
                    matched = True
                
        # Strategy 3: Match by labels (strict matching)
        if not matched:
            if (pod_app_name == component_lower or
                pod_instance == component_lower or
                labels.get("app", "").lower() == component_lower):
                matched = True
                
        # Strategy 4: Match by pod name (stricter - exact match or starts-with, not substring)
        if not matched:
            if (pod_name == component_lower or
                pod_name.startswith(component_lower + "-")):
                matched = True
                
        if matched:
            component_pods.append(pod)
    return component_pods


def _format_pod(pod) -> Dict[str, Any]:
    status = pod.status.phase or "Unknown"
                
    # Calculate ready containers
    ready_containers = sum(1 for container_status in (pod.status.container_statuses or []) if container_status.ready)
    total_containers = len(pod.status.container_statuses or [])
    ready_str = f"{ready_containers}/{total_containers}" if total_containers > 0 else "0/0"
                
    # Get restart count
    restarts = sum(container_status.restart_count for container_status in (pod.status.container_statuses or []))
                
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
                
    # Why a container isn't running (CrashLoopBackOff, ImagePullBackOff, ...):
    # the pod *phase* stays "Running"/"Pending" for these.
    reason = pod.status.reason
    for container_status in (pod.status.container_statuses or []):
        state = container_status.state
        if state is not None and state.waiting is not None and state.waiting.reason:
            reason = state.waiting.reason
            break
        if (
            state is not None
            and state.terminated is not None
            and state.terminated.reason
            and state.terminated.reason != "Completed"
            and not container_status.ready
        ):
            reason = state.terminated.reason
            break

    return {
        "name": pod.metadata.name,
        "status": status,
        "ready": ready_str,
        "restarts": restarts,
        "age": age,
        "namespace": pod.metadata.namespace,
        "reason": reason,
    }


# Most specific first. Helm charts set instance=<release>; subcharts (e.g. Postgres)
# keep the parent's instance but have their own name, so instance covers them.
_POD_LABEL_SELECTORS = (
    "app.kubernetes.io/instance={name}",
    "app.kubernetes.io/name={name}",
    "release={name}",
    "app={name}",
)


def _pod_matches_labels(pod, component_name: str) -> bool:
    """Same rule as the selectors: exact equality on any of the four labels."""
    labels = pod.metadata.labels or {}
    keys = (t.split("=")[0] for t in _POD_LABEL_SELECTORS)
    return any(labels.get(k) == component_name for k in keys)


def _pods_by_labels(v1, namespace: str, component_name: str, filter_locally: bool = False) -> list:
    """Pods that belong to ``component_name`` by label; [] if none or on error.

    ``filter_locally`` filters one (memoisable) full namespace pod list in-process
    instead of asking the API server per selector -- used by the bulk health path,
    where per-app selector calls would never hit the request memo.
    """
    if filter_locally:
        try:
            res = v1.list_namespaced_pod(namespace=namespace)
        except ApiException:
            return []
        return [p for p in res.items if _pod_matches_labels(p, component_name)]
    found: Dict[str, Any] = {}
    for template in _POD_LABEL_SELECTORS:
        try:
            res = v1.list_namespaced_pod(
                namespace=namespace, label_selector=template.format(name=component_name)
            )
        except ApiException:
            return []  # e.g. RBAC: let the full-namespace path decide
        for pod in res.items:
            found[pod.metadata.name] = pod
    return list(found.values())


def _pod_search_names(component_name: str) -> List[str]:
    """Catalog id plus pipeline ``RELEASE_NAME`` default (Helm instance label).

    A claimed app can keep its catalog id (e.g. ``legacy-app``) after the
    live Helm release was renamed (e.g. ``nyxus``). Pod labels follow the
    release, so App Info has to search both names.
    """
    names: List[str] = []
    seen = set()

    def add(raw: str) -> None:
        key = (raw or "").strip()
        if not key or key.lower() in seen:
            return
        seen.add(key.lower())
        names.append(key)

    add(component_name)
    try:
        from app.services import component_service
        from app.services.pipeline_parser import parse_pipeline_yaml

        component_dir = component_service.resolve_component_dir(component_name)
        if component_dir and component_dir.exists():
            data = parse_pipeline_yaml(component_dir)
            rel = (data.get("vars") or {}).get("RELEASE_NAME")
            default = rel.get("default") if isinstance(rel, dict) else rel
            if isinstance(default, str):
                add(default)
    except Exception:
        pass
    return names or [component_name]


def _fast_path_is_complete(apps_v1, namespace: str, component_name: str, pods: list, deployments=None) -> bool:
    """False if a ``<name>`` / ``<name>-*`` workload has no pod in the label result.

    Partly-labelled apps (e.g. release ``dcs`` plus release ``dcs-api`` whose pods
    carry instance=<namespace>) must still get the full legacy matching. Known,
    accepted gap: a ``<name>-*`` Helm release whose workloads are not themselves
    named ``<name>-*`` is not detected (that needed the Helm-secrets list that the
    fast path removed). Any API error means "cannot verify" -> not complete.
    """
    try:
        if deployments is None:
            deployments = apps_v1.list_namespaced_deployment(namespace=namespace)
        statefulsets = apps_v1.list_namespaced_stateful_set(namespace=namespace)
    except ApiException:
        return False
    lower = component_name.lower()
    pod_names = [p.metadata.name.lower() for p in pods]
    for workload in list(deployments.items) + list(statefulsets.items):
        wname = workload.metadata.name.lower()
        if wname == lower or wname.startswith(lower + "-"):
            if not any(pn.startswith(wname + "-") for pn in pod_names):
                return False
    return True


def get_component_deployment_info(
    db: Session,
    component_name: str,
    namespace: Optional[str] = None,
    clients: Optional[Tuple[Any, Any]] = None,
    filter_locally: bool = False,
) -> Dict[str, Any]:
    """
    Get deployment information for a component including pod status.

    ``clients`` is an optional (CoreV1Api-like, AppsV1Api-like) pair, used by the bulk
    health summary to share memoised list calls across apps.
    
    Args:
        db: Database session
        component_name: Name of the component
        namespace: Optional namespace to search in (if not provided, will try to find it)
    
    Returns:
        Dictionary with deployment info including pods list
    """
    # Get current cluster. get_current_cluster_info() re-reads a fresh mounted
    # service-account token when this is the in-cluster connection, so a stale
    # DB-cached token (from before a pod restart rotated it) doesn't 401 against
    # the Kubernetes API.
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise ValueError("No cluster connected")

    # Configure Kubernetes client
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL

    api_client = client.ApiClient(configuration)
    v1 = client.CoreV1Api(api_client)
    apps_v1 = client.AppsV1Api(api_client)
    if clients is not None:
        v1, apps_v1 = clients

    pods_info = []
    deployment_status = None
    found_namespace = namespace
    
    # First, try to get namespace from database (stored during installation)
    # Don't filter by status since we're not using status field anymore
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()
    
    if not found_namespace and component and component.namespace:
        found_namespace = component.namespace
    
    # Try to get namespace from component pipeline if still not found
    if not found_namespace:
        try:
            from app.services import component_service
            from app.services.pipeline_parser import parse_pipeline_yaml
            from pathlib import Path
            
            base_path = Path(__file__).parent.parent
            component_dir = base_path / "components" / component_name
            if component_dir.exists():
                pipeline_data = parse_pipeline_yaml(component_dir)
                # Try to get namespace from pipeline variables
                pipeline_vars = pipeline_data.get("variables", {})
                if "NAMESPACE" in pipeline_vars:
                    # Try to get default value from pipeline variables
                    namespace_var = pipeline_vars.get("NAMESPACE", {})
                    pipeline_default_namespace = namespace_var.get("default")

                    # Build list of namespaces to try, prioritizing the default
                    common_namespaces = []
                    if pipeline_default_namespace:
                        common_namespaces.append(pipeline_default_namespace)
                    # Add other common namespaces
                    common_namespaces.extend([
                        get_default_namespace(db),  # Admin-configured platform default namespace
                        "default",
                        "kube-system",
                        component_name,
                        f"{component_name}-ns"
                    ])
                    # Remove duplicates while preserving order
                    seen = set()
                    unique_namespaces = []
                    for ns in common_namespaces:
                        if ns and ns not in seen:
                            seen.add(ns)
                            unique_namespaces.append(ns)
                    
                    for ns in unique_namespaces:
                        try:
                            v1.read_namespace(name=ns)
                            found_namespace = ns
                            break
                        except:
                            continue
        except:
            pass
    
    # If still no namespace, try to find pods by label selectors
    if not found_namespace:
        # Try common label selectors
        label_selectors = [
            f"app.kubernetes.io/name={component_name}",
            f"app.kubernetes.io/instance={component_name}",
            f"app={component_name}",
            f"release={component_name}",
        ]
        
        for selector in label_selectors:
            try:
                pods = v1.list_pod_for_all_namespaces(label_selector=selector)
                if pods.items:
                    # Get namespace from first pod
                    found_namespace = pods.items[0].metadata.namespace
                    break
            except:
                continue
    
    # Get pods in the namespace
    if found_namespace:
        try:
            search_names = _pod_search_names(component_name)
            deployments = None
            seen_pods: Dict[str, Any] = {}
            fast_ok = True
            for name in search_names:
                found = _pods_by_labels(v1, found_namespace, name, filter_locally)
                if not found:
                    continue
                if deployments is None:
                    try:
                        deployments = apps_v1.list_namespaced_deployment(namespace=found_namespace)
                    except ApiException:
                        deployments = None
                        fast_ok = False
                        seen_pods.clear()
                        break
                if deployments is None or not _fast_path_is_complete(
                    apps_v1, found_namespace, name, found, deployments
                ):
                    fast_ok = False
                    seen_pods.clear()
                    break
                for pod in found:
                    seen_pods[pod.metadata.name] = pod
            component_pods = list(seen_pods.values()) if fast_ok else []
            if not component_pods:
                merged: Dict[str, Any] = {}
                for name in search_names:
                    for pod in _match_pods_slow(v1, apps_v1, found_namespace, name):
                        merged[pod.metadata.name] = pod
                component_pods = list(merged.values())
            pods_info = [_format_pod(p) for p in component_pods]
            search_lower = {n.lower() for n in search_names}

            # Try to get deployment status
            try:
                if deployments is None:
                    deployments = apps_v1.list_namespaced_deployment(namespace=found_namespace)
                for deployment in deployments.items:
                    labels = deployment.metadata.labels or {}
                    dep_name = deployment.metadata.name.lower()
                    if (
                        any(n in dep_name for n in search_lower)
                        or labels.get("app.kubernetes.io/name", "").lower() in search_lower
                    ):
                        conditions = deployment.status.conditions or []
                        for condition in conditions:
                            if condition.type == "Available":
                                deployment_status = condition.status
                                break
            except:
                pass
                
        except ApiException as e:
            return {
                "namespace": found_namespace,
                "pods": [],
                "deployment_status": None,
                "message": f"Error querying namespace: {str(e)}"
            }
    
    # Backfill namespace in database if we found it but it wasn't stored
    if found_namespace and component and not component.namespace:
        try:
            component.namespace = found_namespace
            db.commit()
        except:
            # If update fails, continue anyway
            db.rollback()
            pass
    
    return {
        "namespace": found_namespace,
        "pods": pods_info,
        "deployment_status": deployment_status,
        "message": None if pods_info else "No pods found for this component"
    }


def get_infrastructure_component_status(
    api_client: client.ApiClient,
    component_name: str,
    namespace: Optional[str] = None,
    timeout_seconds: int = 8,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """
    Check the status of an infrastructure component installed via Helm.

    Args:
        api_client: Kubernetes API client
        component_name: Name of the component (e.g., "Headlamp", "MetalLB")
        namespace: Namespace where component is installed (defaults to the
            admin-configured platform default namespace; requires `db` if omitted)
        db: Database session, only needed to resolve `namespace` when omitted

    Returns:
        Dictionary with status information:
        - installed: bool - whether helm release exists
        - status: str - "green", "yellow", or "red"
        - message: str - status message
        - pods: List[Dict] - pod information
    """
    if namespace is None:
        if db is None:
            raise ValueError("get_infrastructure_component_status requires either namespace or db")
        namespace = get_default_namespace(db)
    v1 = client.CoreV1Api(api_client)
    
    # Map component names to their helm release names and label selectors
    component_config = {
        "Headlamp": {
            "helm_release": "headlamp",
            "label_selector": "app.kubernetes.io/name=headlamp"
        },
        "MetalLB": {
            "helm_release": "metallb",
            "label_selector": "app.kubernetes.io/name=metallb"
        },
        "Gateway-Fabric": {
            "helm_release": "nginx-gateway-fabric",
            "label_selector": "app.kubernetes.io/name=nginx-gateway-fabric"
        },
        "kyverno": {
            "helm_release": "kyverno",
            "label_selector": "app.kubernetes.io/part-of=kyverno"
        },
        "mayastor": {
            "helm_release": "mayastor",
            "label_selector": "openebs.io/release=mayastor"
        },
        "percona-operator": {
            "helm_release": "percona-operator",
            "label_selector": "app.kubernetes.io/name=pg-operator"
        },
        "redis-operator": {
            "helm_release": "redis-operator",
            "label_selector": "name=redis-operator"
        }
    }
    
    config = component_config.get(component_name)
    if not config:
        return {
            "installed": False,
            "status": "red",
            "message": f"Unknown component: {component_name}",
            "pods": []
        }
    
    helm_release = config["helm_release"]
    label_selector = config["label_selector"]
    
    # Fetch pods once; use that for both installed-check and status details.
    pods = None
    installed = False
    try:
        pods = v1.list_namespaced_pod(
            namespace=namespace,
            label_selector=label_selector,
            timeout_seconds=timeout_seconds,
            _request_timeout=timeout_seconds,
        )
        installed = len(pods.items) > 0
    except ApiException as e:
        # Log the error for debugging
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to list pods with selector '{label_selector}' in namespace '{namespace}': {e.reason}")
        installed = False
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Exception checking pods for {component_name}: {str(e)}")
        installed = False
    
    if not installed:
        return {
            "installed": False,
            "status": "red",
            "message": "Not installed",
            "pods": []
        }
    
    # Reuse already-fetched pods with the label selector
    pods_info = []
    try:
        pod_items = pods.items if pods is not None else []
        total_pods = len(pod_items)
        ready_pods = 0
        running_pods = 0
        pending_pods = 0
        failed_pods = 0

        for pod in pod_items:
            phase = pod.status.phase.lower() if pod.status.phase else "unknown"
            ready = False
            
            # Check if pod is ready
            if pod.status.conditions:
                for condition in pod.status.conditions:
                    if condition.type == "Ready" and condition.status == "True":
                        ready = True
                        break
            
            # Count ready containers
            ready_containers = 0
            total_containers = len(pod.spec.containers) if pod.spec.containers else 0
            if pod.status.container_statuses:
                for container_status in pod.status.container_statuses:
                    if container_status.ready:
                        ready_containers += 1
            
            pods_info.append({
                "name": pod.metadata.name,
                "phase": phase,
                "ready": ready,
                "ready_containers": f"{ready_containers}/{total_containers}",
                "restarts": sum([cs.restart_count for cs in pod.status.container_statuses or []]),
                "namespace": pod.metadata.namespace
            })
            
            # Store first pod name for Headlamp access
            if component_name == "Headlamp" and len(pods_info) == 1:
                # We can use this pod name later if needed for port-forwarding
                pass
            
            if phase == "running":
                running_pods += 1
                if ready:
                    ready_pods += 1
            elif phase == "pending":
                pending_pods += 1
            elif phase == "failed":
                failed_pods += 1
        
        # Determine status
        if total_pods == 0:
            status = "red"
            message = "No pods found"
        elif failed_pods > 0:
            status = "red"
            message = f"{failed_pods} pod(s) failed"
        elif pending_pods > 0 or ready_pods < total_pods:
            status = "yellow"
            message = f"{ready_pods}/{total_pods} pods ready"
        else:
            status = "green"
            message = f"All {total_pods} pod(s) running and healthy"
        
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
                "failed": failed_pods
            }
        }
    except ApiException as e:
        if e.status == 404:
            # Namespace doesn't exist
            return {
                "installed": False,
                "status": "red",
                "message": f"Namespace '{namespace}' not found",
                "pods": []
            }
        else:
            return {
                "installed": False,
                "status": "red",
                "message": f"Error checking pods: {e.reason}",
                "pods": []
            }
    except Exception as e:
        return {
            "installed": False,
            "status": "red",
            "message": f"Error: {str(e)}",
            "pods": []
        }



