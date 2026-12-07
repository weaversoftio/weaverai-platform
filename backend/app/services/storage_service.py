"""Persistent volume claims (PVCs) of Helm-installed apps, and leftovers after an uninstall.

``helm uninstall`` removes an app but keeps its data volumes (StatefulSet and chart
PVCs). This lists an app's volumes, finds volumes that belong to no installed release
and no running pod, and deletes a volume that nothing mounts.

Uses a fresh ``kubernetes.client.ApiClient`` per call from the connected cluster's
credentials, like ``cluster_monitoring_service``.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models
from app.k8s_tls import K8S_VERIFY_SSL
from app.services import component_service
from app.services.cluster_service import get_current_cluster_info
from app.services.helm_release_cache import get_installed_releases
from app.services.pipeline_parser import parse_pipeline_yaml

logger = logging.getLogger(__name__)

# Helm charts label their objects with the release name under this key; only volumes
# that carry it are listed or deletable here.
INSTANCE_LABEL = "app.kubernetes.io/instance"

_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
_ENDED_PHASES = {"Succeeded", "Failed"}


class StorageError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def validate_name(value: str, what: str) -> str:
    if not value or len(value) > 253 or not _NAME_RE.match(value):
        raise StorageError(400, f"Invalid {what}")
    return value


def _core_api(db: Session) -> client.CoreV1Api:
    info = get_current_cluster_info(db)
    if not info:
        raise StorageError(503, "No cluster is connected")
    configuration = client.Configuration()
    configuration.host = info["api_url"].rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    return client.CoreV1Api(client.ApiClient(configuration))


def app_release_and_namespace(db: Session, name: str) -> Tuple[str, str]:
    """Helm release name and namespace of an app: what it was installed with, else the
    catalog defaults from its ``pipeline.yaml``."""
    name = validate_name(name.strip().lower(), "app name")
    row = db.query(models.InfrastructureComponent).filter(models.InfrastructureComponent.name == name).first()
    vars_section: Dict[str, Any] = {}
    component_dir = component_service.resolve_component_dir(name, "components")
    if component_dir and component_dir.exists():
        try:
            vars_section = parse_pipeline_yaml(component_dir).get("vars", {}) or {}
        except Exception:
            logger.warning("Could not read pipeline.yaml of %s", name, exc_info=True)

    def default_of(key: str) -> Optional[str]:
        definition = vars_section.get(key)
        if isinstance(definition, dict):
            definition = definition.get("default")
        return definition.strip() if isinstance(definition, str) and definition.strip() else None

    release = default_of("RELEASE_NAME") or name
    namespace = (row.namespace if row and row.namespace else None) or default_of("NAMESPACE") or "platform"
    return release.lower(), namespace


def _mounted_claims(v1: client.CoreV1Api, namespace: Optional[str]) -> Dict[Tuple[str, str], List[str]]:
    """(namespace, claim) -> names of the pods that still mount it."""
    pods = (
        v1.list_namespaced_pod(namespace=namespace)
        if namespace
        else v1.list_pod_for_all_namespaces()
    )
    users: Dict[Tuple[str, str], List[str]] = {}
    for pod in pods.items:
        if (pod.status.phase if pod.status else None) in _ENDED_PHASES:
            continue
        for volume in pod.spec.volumes or []:
            if volume.persistent_volume_claim:
                key = (pod.metadata.namespace, volume.persistent_volume_claim.claim_name)
                users.setdefault(key, []).append(pod.metadata.name)
    return users


def _volume(pvc, users: Dict[Tuple[str, str], List[str]]) -> Dict[str, Any]:
    meta = pvc.metadata
    spec = pvc.spec
    requests = (spec.resources.requests if spec and spec.resources else None) or {}
    pods = sorted(users.get((meta.namespace, meta.name), []))
    return {
        "name": meta.name,
        "namespace": meta.namespace,
        "release": (meta.labels or {}).get(INSTANCE_LABEL),
        "size": requests.get("storage"),
        "status": pvc.status.phase if pvc.status else None,
        "storage_class": spec.storage_class_name if spec else None,
        "created_at": meta.creation_timestamp.isoformat() if meta.creation_timestamp else None,
        "in_use_by": pods,
    }


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ApiException as exc:
        if exc.status == 404:
            raise StorageError(404, "Not found") from exc
        logger.warning("Kubernetes API error (%s): %s", exc.status, exc.reason)
        raise StorageError(502, f"Kubernetes API error: {exc.reason}") from exc


def list_app_volumes(db: Session, name: str) -> Dict[str, Any]:
    release, namespace = app_release_and_namespace(db, name)
    v1 = _core_api(db)
    pvcs = _call(
        v1.list_namespaced_persistent_volume_claim,
        namespace=namespace,
        label_selector=f"{INSTANCE_LABEL}={release}",
    )
    users = _mounted_claims(v1, namespace)
    volumes = sorted((_volume(p, users) for p in pvcs.items), key=lambda v: v["name"])
    return {"app": name.strip().lower(), "release": release, "namespace": namespace, "volumes": volumes}


def list_unused_volumes(db: Session) -> List[Dict[str, Any]]:
    """Volumes of a Helm release that is no longer installed and that no pod mounts."""
    v1 = _core_api(db)
    pvcs = _call(v1.list_persistent_volume_claim_for_all_namespaces, label_selector=INSTANCE_LABEL)
    users = _mounted_claims(v1, None)
    installed: Dict[str, frozenset] = {}
    unused: List[Dict[str, Any]] = []
    for pvc in pvcs.items:
        volume = _volume(pvc, users)
        if volume["in_use_by"] or not volume["release"]:
            continue
        namespace = volume["namespace"]
        if namespace not in installed:
            installed[namespace] = get_installed_releases(v1.api_client, namespace)
        if volume["release"].lower() in installed[namespace]:
            continue
        unused.append(volume)
    return sorted(unused, key=lambda v: (v["namespace"], v["name"]))


def delete_volume(db: Session, namespace: str, name: str) -> None:
    namespace = validate_name(namespace, "namespace")
    name = validate_name(name, "volume name")
    v1 = _core_api(db)
    pvc = _call(v1.read_namespaced_persistent_volume_claim, name, namespace)
    if not (pvc.metadata.labels or {}).get(INSTANCE_LABEL):
        raise StorageError(403, "Only volumes created by a Helm release can be deleted here")
    pods = _mounted_claims(v1, namespace).get((namespace, name), [])
    if pods:
        raise StorageError(409, f"Volume is in use by: {', '.join(sorted(pods))}")
    _call(v1.delete_namespaced_persistent_volume_claim, name, namespace)
    logger.info("Deleted persistent volume claim %s/%s", namespace, name)
