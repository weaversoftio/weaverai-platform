"""Cluster monitoring service -- metrics-server / kube-prometheus-stack
install-status probing, plus node and pod CPU/memory/disk/network usage
sourced from Prometheus's HTTP query API.

Kubernetes API calls (metrics-server presence check) use a fresh
``kubernetes.client.ApiClient`` built per call from the currently-connected
cluster's credentials, matching ``cluster_service.get_cluster_overview`` /
``gpu_operator_service``'s pattern. Prometheus itself is queried over plain
HTTP via ``httpx`` (there's no python client for the Prometheus HTTP API in
this repo, and it's a simple REST surface), matching
``openwebui_bridge.py``'s bridge-call pattern of talking to an in-cluster
Service by DNS name rather than a client library.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional

import httpx
from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models
from app.k8s_tls import K8S_VERIFY_SSL
from app.services.cluster_service import get_current_cluster_info

logger = logging.getLogger(__name__)

PROMETHEUS_COMPONENT_NAME = "kube-prometheus-stack"
PROMETHEUS_DEFAULT_NAMESPACE = "monitoring"

# NOTE: this is the well-known *upstream* kube-prometheus-stack chart default
# Service name for the Prometheus server itself
# (``{release-name}-kube-prometheus-prometheus``, port 9090) -- it has NOT been
# verified against the chart actually vendored by the parallel Installation/
# catalog task (release name ``kube-prometheus-stack`` in namespace
# ``monitoring``, per that task's instructions). Confirm the real Service
# name/port once that chart lands (`kubectl get svc -n monitoring`) and update
# these two constants if they differ.
PROMETHEUS_SERVICE_NAME = f"{PROMETHEUS_COMPONENT_NAME}-kube-prometheus-prometheus"
PROMETHEUS_PORT = 9090

METRICS_SERVER_GROUP = "metrics.k8s.io"
METRICS_SERVER_VERSION = "v1beta1"
METRICS_SERVER_NODES_PLURAL = "nodes"

# Rate window used for all counter-based PromQL queries below.
_RATE_WINDOW = "5m"


# k8s DNS names: namespace = DNS label (<=63), pod = DNS subdomain (<=253).
_NAMESPACE_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
_POD_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
MAX_SERIES_PODS = 50


def validate_namespace(namespace: str) -> str:
    """Reject anything that isn't a k8s namespace name before PromQL interpolation."""
    if not isinstance(namespace, str) or len(namespace) > 63 or not _NAMESPACE_RE.match(namespace):
        raise ValueError(f"invalid namespace name: {namespace!r}")
    return namespace


def validate_pod_name(pod: str) -> str:
    """Reject anything that isn't a k8s pod name before PromQL interpolation."""
    if not isinstance(pod, str) or len(pod) > 253 or not _POD_NAME_RE.match(pod):
        raise ValueError(f"invalid pod name: {pod!r}")
    return pod


class PrometheusNotInstalled(Exception):
    """kube-prometheus-stack isn't installed (or has no resolvable base URL)."""


class PrometheusQueryError(Exception):
    """A Prometheus query failed: non-2xx response, bad payload, or connection error."""


NOT_INSTALLED_MESSAGE = (
    "kube-prometheus-stack is not installed; install it from the UI & Monitor "
    "catalog category first."
)


# --- Kubernetes client helpers ----------------------------------------------

def _create_api_client(cluster_info: Dict[str, str]) -> client.ApiClient:
    """Create a Kubernetes API client from cluster info (mirrors gpu_operator_service)."""
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    return client.ApiClient(configuration)


def _custom_objects_api(db: Session) -> Optional[client.CustomObjectsApi]:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return None
    return client.CustomObjectsApi(_create_api_client(cluster_info))


# --- Install-status checks ---------------------------------------------------

def is_metrics_server_installed(db: Session) -> bool:
    """Probe the metrics.k8s.io aggregated API rather than checking Helm/DB
    state -- metrics-server's presence is what actually matters for
    `kubectl top`-style queries, regardless of how it got installed."""
    api = _custom_objects_api(db)
    if api is None:
        return False
    try:
        api.list_cluster_custom_object(
            group=METRICS_SERVER_GROUP,
            version=METRICS_SERVER_VERSION,
            plural=METRICS_SERVER_NODES_PLURAL,
        )
        return True
    except ApiException:
        return False
    except Exception:
        return False


def is_prometheus_installed(db: Session) -> bool:
    comp = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == PROMETHEUS_COMPONENT_NAME)
        .filter(models.InfrastructureComponent.status == "installed")
        .first()
    )
    return comp is not None


def resolve_prometheus_base_url(db: Session) -> str:
    """In-cluster URL for the Prometheus server (mirrors
    ``openwebui_bridge.resolve_base_url``'s override-field-vs-derive shape;
    there's no per-instance override field for Prometheus today, so this is
    pure derivation from the installed ``InfrastructureComponent`` row)."""
    comp = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == PROMETHEUS_COMPONENT_NAME)
        .filter(models.InfrastructureComponent.status == "installed")
        .first()
    )
    if comp is None:
        raise PrometheusNotInstalled(NOT_INSTALLED_MESSAGE)
    namespace = comp.namespace or PROMETHEUS_DEFAULT_NAMESPACE
    return f"http://{PROMETHEUS_SERVICE_NAME}.{namespace}.svc.cluster.local:{PROMETHEUS_PORT}"


# --- Prometheus HTTP API ------------------------------------------------------

def _prom_request(base_url: str, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{base_url}{path}"
    try:
        resp = httpx.get(url, params=params, timeout=10.0)
    except httpx.HTTPError as e:
        raise PrometheusQueryError(f"could not reach Prometheus at {base_url}: {e}") from e

    if resp.status_code // 100 != 2:
        raise PrometheusQueryError(
            f"Prometheus query failed with HTTP {resp.status_code}: {resp.text[:500]}"
        )

    try:
        payload = resp.json()
    except ValueError as e:
        raise PrometheusQueryError(f"Prometheus returned a non-JSON response: {e}") from e

    if payload.get("status") != "success":
        raise PrometheusQueryError(
            f"Prometheus query returned an error: {payload.get('error', payload)}"
        )
    return payload.get("data", {}) or {}


def _prom_query(base_url: str, promql: str) -> List[Dict[str, Any]]:
    """Instant query against /api/v1/query. Returns the raw `data.result` vector."""
    data = _prom_request(base_url, "/api/v1/query", {"query": promql})
    return data.get("result", []) or []


def _prom_query_range(
    base_url: str, promql: str, start: float, end: float, step: str
) -> List[Dict[str, Any]]:
    """Range query against /api/v1/query_range. Returns the raw `data.result` matrix."""
    data = _prom_request(
        base_url,
        "/api/v1/query_range",
        {"query": promql, "start": start, "end": end, "step": step},
    )
    return data.get("result", []) or []


def _instant_values_by_label(results: List[Dict[str, Any]], label: str) -> Dict[str, float]:
    """Flatten an instant-query vector into {label_value: float}, skipping
    entries with a missing label or unparsable value rather than raising."""
    out: Dict[str, float] = {}
    for item in results:
        key = (item.get("metric") or {}).get(label)
        if key is None:
            continue
        try:
            out[key] = float(item["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return out


# --- Public: node/pod usage ---------------------------------------------------

def get_node_usage(db: Session) -> Dict[str, Any]:
    """Per-node CPU/memory/disk/network usage, aggregated by the `instance`
    label (node-exporter's target identity, typically `<node-ip>:9100`)."""
    if not is_prometheus_installed(db):
        raise PrometheusNotInstalled(NOT_INSTALLED_MESSAGE)
    base_url = resolve_prometheus_base_url(db)

    cpu_usage = _instant_values_by_label(
        _prom_query(
            base_url,
            f'1 - avg by (instance) (rate(node_cpu_seconds_total{{mode="idle"}}[{_RATE_WINDOW}]))',
        ),
        "instance",
    )
    mem_available = _instant_values_by_label(
        _prom_query(base_url, "node_memory_MemAvailable_bytes"), "instance"
    )
    mem_total = _instant_values_by_label(
        _prom_query(base_url, "node_memory_MemTotal_bytes"), "instance"
    )
    disk_available = _instant_values_by_label(
        _prom_query(
            base_url,
            'sum by (instance) (node_filesystem_avail_bytes{fstype!="tmpfs"})',
        ),
        "instance",
    )
    disk_total = _instant_values_by_label(
        _prom_query(
            base_url,
            'sum by (instance) (node_filesystem_size_bytes{fstype!="tmpfs"})',
        ),
        "instance",
    )
    net_receive = _instant_values_by_label(
        _prom_query(
            base_url,
            f"sum by (instance) (rate(node_network_receive_bytes_total[{_RATE_WINDOW}]))",
        ),
        "instance",
    )
    net_transmit = _instant_values_by_label(
        _prom_query(
            base_url,
            f"sum by (instance) (rate(node_network_transmit_bytes_total[{_RATE_WINDOW}]))",
        ),
        "instance",
    )

    instances = sorted(
        set(cpu_usage)
        | set(mem_total)
        | set(disk_total)
        | set(net_receive)
        | set(net_transmit)
    )

    nodes = []
    for instance in instances:
        total_mem = mem_total.get(instance)
        avail_mem = mem_available.get(instance)
        mem_used_ratio = None
        mem_used_bytes = None
        if total_mem is not None and avail_mem is not None and total_mem > 0:
            mem_used_bytes = total_mem - avail_mem
            mem_used_ratio = mem_used_bytes / total_mem

        total_disk = disk_total.get(instance)
        avail_disk = disk_available.get(instance)
        disk_used_ratio = None
        disk_used_bytes = None
        if total_disk is not None and avail_disk is not None and total_disk > 0:
            disk_used_bytes = total_disk - avail_disk
            disk_used_ratio = disk_used_bytes / total_disk

        nodes.append(
            {
                "instance": instance,
                "cpu_usage_ratio": cpu_usage.get(instance),
                "memory_total_bytes": total_mem,
                "memory_used_bytes": mem_used_bytes,
                "memory_used_ratio": mem_used_ratio,
                "disk_total_bytes": total_disk,
                "disk_used_bytes": disk_used_bytes,
                "disk_used_ratio": disk_used_ratio,
                "network_receive_bytes_per_second": net_receive.get(instance),
                "network_transmit_bytes_per_second": net_transmit.get(instance),
            }
        )

    return {"available": True, "nodes": nodes}


def _pod_label_matcher(namespace: Optional[str]) -> str:
    parts = ['container!=""', 'container!="POD"']
    if namespace:
        parts.append(f'namespace="{validate_namespace(namespace)}"')
    return ",".join(parts)


def get_pod_usage(db: Session, namespace: Optional[str] = None) -> Dict[str, Any]:
    """Per-pod CPU/memory usage, optionally filtered to a single namespace."""
    if not is_prometheus_installed(db):
        raise PrometheusNotInstalled(NOT_INSTALLED_MESSAGE)
    base_url = resolve_prometheus_base_url(db)

    matcher = _pod_label_matcher(namespace)
    cpu_results = _prom_query(
        base_url,
        f"sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{{{matcher}}}[{_RATE_WINDOW}]))",
    )
    mem_results = _prom_query(
        base_url,
        f"sum by (namespace, pod) (container_memory_working_set_bytes{{{matcher}}})",
    )

    def _by_pod(results: List[Dict[str, Any]]) -> Dict[Any, float]:
        out: Dict[Any, float] = {}
        for item in results:
            metric = item.get("metric") or {}
            key = (metric.get("namespace"), metric.get("pod"))
            if key[0] is None or key[1] is None:
                continue
            try:
                out[key] = float(item["value"][1])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
        return out

    cpu_by_pod = _by_pod(cpu_results)
    mem_by_pod = _by_pod(mem_results)

    keys = sorted(
        set(cpu_by_pod) | set(mem_by_pod),
        key=lambda k: (k[0] or "", k[1] or ""),
    )
    pods = [
        {
            "namespace": ns,
            "pod": pod,
            "cpu_usage_cores": cpu_by_pod.get((ns, pod)),
            "memory_working_set_bytes": mem_by_pod.get((ns, pod)),
        }
        for ns, pod in keys
    ]

    return {"available": True, "namespace_filter": namespace, "pods": pods}


def _matrix_series(results: List[Dict[str, Any]]) -> Dict[str, List[List[float]]]:
    """Flatten a range-query matrix into {pod: [[ts, value], ...]}."""
    out: Dict[str, List[List[float]]] = {}
    for item in results:
        pod = (item.get("metric") or {}).get("pod")
        if pod is None:
            continue
        points: List[List[float]] = []
        for raw in item.get("values") or []:
            try:
                points.append([float(raw[0]), float(raw[1])])
            except (IndexError, TypeError, ValueError):
                continue
        out[pod] = points
    return out


def _resource_by_pod(
    base_url: str, metric: str, resource: str, namespace: str, pod_regex: str
) -> Dict[str, float]:
    """Sum per pod of a kube-state-metrics container resource metric; {} if
    kube-state-metrics data is unavailable."""
    try:
        results = _prom_query(
            base_url,
            f'sum by (pod) ({metric}{{namespace="{namespace}",pod=~"{pod_regex}",resource="{resource}"}})',
        )
    except PrometheusQueryError:
        return {}
    return _instant_values_by_label(results, "pod")


def get_pod_series(
    db: Session, namespace: str, pods: List[str], minutes: int, step: str
) -> Dict[str, Any]:
    """Per-pod CPU (cores) and working-set memory (bytes) time series over the
    last ``minutes``, plus requests/limits (None when kube-state-metrics has
    no data). Returns ``available: False`` if Prometheus isn't installed.

    Raises ValueError on an invalid namespace/pod name (before any query)."""
    validate_namespace(namespace)
    if len(pods) > MAX_SERIES_PODS:
        raise ValueError(f"too many pods (max {MAX_SERIES_PODS})")
    for pod in pods:
        validate_pod_name(pod)
    if not is_prometheus_installed(db):
        return {"available": False, "pods": []}
    if not pods:
        return {"available": True, "pods": []}
    base_url = resolve_prometheus_base_url(db)

    # '.' is the only regex metacharacter a validated pod name can contain;
    # "\\." inside a PromQL double-quoted string is the regex \.
    pod_regex = "|".join(p.replace(".", "\\\\.") for p in pods)
    matcher = f'namespace="{namespace}",pod=~"{pod_regex}",container!="",container!="POD"'
    end = time.time()
    start = end - minutes * 60

    cpu = _matrix_series(_prom_query_range(
        base_url,
        f"sum by (pod) (rate(container_cpu_usage_seconds_total{{{matcher}}}[{_RATE_WINDOW}]))",
        start, end, step,
    ))
    mem = _matrix_series(_prom_query_range(
        base_url,
        f"sum by (pod) (container_memory_working_set_bytes{{{matcher}}})",
        start, end, step,
    ))
    cpu_req = _resource_by_pod(base_url, "kube_pod_container_resource_requests", "cpu", namespace, pod_regex)
    cpu_lim = _resource_by_pod(base_url, "kube_pod_container_resource_limits", "cpu", namespace, pod_regex)
    mem_req = _resource_by_pod(base_url, "kube_pod_container_resource_requests", "memory", namespace, pod_regex)
    mem_lim = _resource_by_pod(base_url, "kube_pod_container_resource_limits", "memory", namespace, pod_regex)

    return {
        "available": True,
        "pods": [
            {
                "pod": pod,
                "cpu": cpu.get(pod, []),
                "mem": mem.get(pod, []),
                "cpu_request": cpu_req.get(pod),
                "cpu_limit": cpu_lim.get(pod),
                "mem_request": mem_req.get(pod),
                "mem_limit": mem_lim.get(pod),
            }
            for pod in pods
        ],
    }
