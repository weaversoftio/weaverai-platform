"""Security audit service -- RBAC over-broad-permission findings, NetworkPolicy
coverage, pod/container hardening findings, and (once trivy-operator is
installed) per-image CVE findings sourced from its `VulnerabilityReport` CRs.

Entirely read-only: every function here only *inspects* live cluster state
(list/get calls) -- nothing here patches, creates, or deletes anything.

Kubernetes API calls use a fresh ``kubernetes.client.ApiClient`` built per call
from the currently-connected cluster's credentials, mirroring
``gpu_operator_service``'s / ``cluster_service.get_cluster_overview``'s pattern.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models
from app.k8s_tls import K8S_VERIFY_SSL
from app.services.cluster_service import get_current_cluster_info

logger = logging.getLogger(__name__)

TRIVY_OPERATOR_COMPONENT_NAME = "trivy-operator"

# Trivy-operator's VulnerabilityReport CRD -- namespace-scoped (one report per
# scanned workload container, in the workload's own namespace). Despite the
# name, `CustomObjectsApi.list_cluster_custom_object` (no `namespace=` kwarg)
# is the right call here too: for a namespaced CRD the Kubernetes API server's
# collection endpoint at `/apis/{group}/{version}/{plural}` (no namespace
# segment) returns matching objects across *all* namespaces, which is exactly
# what "list all image vulnerability reports on the cluster" needs -- no need
# to enumerate namespaces and call the namespaced variant once per namespace.
TRIVY_GROUP = "aquasecurity.github.io"
TRIVY_VERSION = "v1alpha1"
VULNERABILITY_REPORT_PLURAL = "vulnerabilityreports"

TRIVY_NOT_INSTALLED_MESSAGE = (
    "trivy-operator is not installed; install it from the UI & Monitor catalog "
    "category first to get image vulnerability scan results."
)

DEFAULT_EXCLUDED_NAMESPACES = ("kube-system", "kube-public")

SEVERITY_ORDER = ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL")
DEFAULT_SEVERITY_THRESHOLD = "HIGH"

CLUSTER_ADMIN_ROLE_NAME = "cluster-admin"
_WILDCARD = "*"


# --- Kubernetes client helpers ----------------------------------------------

def _create_api_client(cluster_info: Dict[str, str]) -> client.ApiClient:
    """Create a Kubernetes API client from cluster info (mirrors gpu_operator_service)."""
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    return client.ApiClient(configuration)


def _core_v1_api(db: Session) -> Optional[client.CoreV1Api]:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return None
    return client.CoreV1Api(_create_api_client(cluster_info))


def _rbac_v1_api(db: Session) -> Optional[client.RbacAuthorizationV1Api]:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return None
    return client.RbacAuthorizationV1Api(_create_api_client(cluster_info))


def _networking_v1_api(db: Session) -> Optional[client.NetworkingV1Api]:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return None
    return client.NetworkingV1Api(_create_api_client(cluster_info))


def _custom_objects_api(db: Session) -> Optional[client.CustomObjectsApi]:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return None
    return client.CustomObjectsApi(_create_api_client(cluster_info))


# --- RBAC findings -------------------------------------------------------------

def _rule_has_wildcard(rule: Any) -> bool:
    verbs = getattr(rule, "verbs", None) or []
    resources = getattr(rule, "resources", None) or []
    api_groups = getattr(rule, "api_groups", None) or []
    return _WILDCARD in verbs or _WILDCARD in resources or _WILDCARD in api_groups


def _role_has_wildcard(rules: Optional[List[Any]]) -> bool:
    return any(_rule_has_wildcard(rule) for rule in (rules or []))


def _subjects_summary(subjects: Optional[List[Any]]) -> List[Dict[str, Optional[str]]]:
    return [
        {
            "kind": getattr(s, "kind", None),
            "name": getattr(s, "name", None),
            "namespace": getattr(s, "namespace", None),
        }
        for s in (subjects or [])
    ]


def get_rbac_findings(db: Session) -> Dict[str, Any]:
    """Flags ClusterRoles/Roles granting a wildcard verb/resource/apiGroup, and
    any *Binding that attaches subjects to `cluster-admin` or such a role."""
    rbac_api = _rbac_v1_api(db)
    if rbac_api is None:
        return {"available": False, "error": "No cluster connected", "findings": []}

    findings: List[Dict[str, Any]] = []

    try:
        cluster_roles = rbac_api.list_cluster_role()
    except ApiException as e:
        return {"available": False, "error": f"Error listing ClusterRoles: {e.reason}", "findings": findings}
    except Exception as e:
        return {"available": False, "error": str(e), "findings": findings}

    wildcard_cluster_roles = {
        role.metadata.name
        for role in (cluster_roles.items or [])
        if _role_has_wildcard(role.rules)
    }
    for name in sorted(wildcard_cluster_roles):
        findings.append(
            {
                "kind": "ClusterRole",
                "name": name,
                "reason": "grants a wildcard (*) verb, resource, or apiGroup",
                "severity": "high",
            }
        )

    try:
        cluster_role_bindings = rbac_api.list_cluster_role_binding()
    except ApiException as e:
        return {
            "available": False,
            "error": f"Error listing ClusterRoleBindings: {e.reason}",
            "findings": findings,
        }
    except Exception as e:
        return {"available": False, "error": str(e), "findings": findings}

    for binding in cluster_role_bindings.items or []:
        role_ref = binding.role_ref
        role_ref_name = role_ref.name if role_ref else None
        subjects = _subjects_summary(binding.subjects)

        if role_ref_name == CLUSTER_ADMIN_ROLE_NAME:
            findings.append(
                {
                    "kind": "ClusterRoleBinding",
                    "name": binding.metadata.name,
                    "reason": f"binds subjects to {CLUSTER_ADMIN_ROLE_NAME}",
                    "severity": "high",
                    "subjects": subjects,
                }
            )
        elif role_ref_name in wildcard_cluster_roles:
            findings.append(
                {
                    "kind": "ClusterRoleBinding",
                    "name": binding.metadata.name,
                    "reason": (
                        f"binds subjects to ClusterRole {role_ref_name!r}, which grants a "
                        "wildcard permission"
                    ),
                    "severity": "high",
                    "subjects": subjects,
                }
            )

    try:
        role_bindings = rbac_api.list_role_binding_for_all_namespaces()
    except ApiException as e:
        return {
            "available": True,
            "error": f"Error listing namespaced RoleBindings: {e.reason}",
            "findings": findings,
        }
    except Exception as e:
        return {"available": True, "error": str(e), "findings": findings}

    try:
        namespaced_roles = rbac_api.list_role_for_all_namespaces()
        namespaced_role_items = namespaced_roles.items or []
    except Exception:
        namespaced_role_items = []

    wildcard_roles = {
        (role.metadata.namespace, role.metadata.name)
        for role in namespaced_role_items
        if _role_has_wildcard(role.rules)
    }

    for binding in role_bindings.items or []:
        role_ref = binding.role_ref
        if role_ref is None:
            continue
        namespace = binding.metadata.namespace
        subjects = _subjects_summary(binding.subjects)

        if role_ref.kind == "ClusterRole":
            if role_ref.name == CLUSTER_ADMIN_ROLE_NAME:
                findings.append(
                    {
                        "kind": "RoleBinding",
                        "name": binding.metadata.name,
                        "namespace": namespace,
                        "reason": f"binds subjects to {CLUSTER_ADMIN_ROLE_NAME} within this namespace",
                        "severity": "high",
                        "subjects": subjects,
                    }
                )
            elif role_ref.name in wildcard_cluster_roles:
                findings.append(
                    {
                        "kind": "RoleBinding",
                        "name": binding.metadata.name,
                        "namespace": namespace,
                        "reason": (
                            f"binds subjects to ClusterRole {role_ref.name!r}, which grants a "
                            "wildcard permission"
                        ),
                        "severity": "high",
                        "subjects": subjects,
                    }
                )
        elif role_ref.kind == "Role" and (namespace, role_ref.name) in wildcard_roles:
            findings.append(
                {
                    "kind": "RoleBinding",
                    "name": binding.metadata.name,
                    "namespace": namespace,
                    "reason": (
                        f"binds subjects to Role {role_ref.name!r}, which grants a wildcard "
                        "permission"
                    ),
                    "severity": "high",
                    "subjects": subjects,
                }
            )

    return {"available": True, "findings": findings}


# --- NetworkPolicy coverage ----------------------------------------------------

def get_network_policy_coverage(
    db: Session, exclude_namespaces: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Namespaces with zero NetworkPolicy objects (`kube-system`/`kube-public`
    excluded by default). Phrased carefully: this reports the *absence of
    NetworkPolicy resources*, never whether the CNI is actually enforcing
    anything -- a cluster could have full default-deny behavior with zero
    NetworkPolicy objects (unlikely) or none at all despite objects existing
    (CNI doesn't support them), and this check can't distinguish either case.
    """
    excluded = set(exclude_namespaces if exclude_namespaces is not None else DEFAULT_EXCLUDED_NAMESPACES)

    core_api = _core_v1_api(db)
    networking_api = _networking_v1_api(db)
    if core_api is None or networking_api is None:
        return {"available": False, "error": "No cluster connected", "namespaces_without_policies": []}

    try:
        namespaces = [ns.metadata.name for ns in (core_api.list_namespace().items or [])]
    except ApiException as e:
        return {
            "available": False,
            "error": f"Error listing namespaces: {e.reason}",
            "namespaces_without_policies": [],
        }
    except Exception as e:
        return {"available": False, "error": str(e), "namespaces_without_policies": []}

    try:
        policies = networking_api.list_network_policy_for_all_namespaces()
    except ApiException as e:
        return {
            "available": False,
            "error": f"Error listing NetworkPolicies: {e.reason}",
            "namespaces_without_policies": [],
        }
    except Exception as e:
        return {"available": False, "error": str(e), "namespaces_without_policies": []}

    namespaces_with_policies = {
        policy.metadata.namespace for policy in (policies.items or [])
    }

    namespaces_without_policies = sorted(
        ns for ns in namespaces if ns not in namespaces_with_policies and ns not in excluded
    )

    return {
        "available": True,
        "namespaces_without_policies": namespaces_without_policies,
        "note": (
            "'no NetworkPolicy objects found' means exactly that -- it does not confirm "
            "or rule out active CNI-level network enforcement."
        ),
    }


# --- Workload hardening findings ----------------------------------------------

def _container_hardening_issues(
    container: Any, pod_run_as_non_root: Optional[bool]
) -> List[str]:
    sc = container.security_context
    issues: List[str] = []

    if getattr(sc, "privileged", None):
        issues.append("privileged: true")

    run_as_non_root = getattr(sc, "run_as_non_root", None) if sc else None
    effective_run_as_non_root = (
        run_as_non_root if run_as_non_root is not None else pod_run_as_non_root
    )
    if not effective_run_as_non_root:
        issues.append("runAsNonRoot not set to true (container or pod level)")

    if getattr(sc, "allow_privilege_escalation", None):
        issues.append("allowPrivilegeEscalation: true")

    resources = container.resources
    limits = (getattr(resources, "limits", None) or {}) if resources else {}
    if "cpu" not in limits:
        issues.append("missing resources.limits.cpu")
    if "memory" not in limits:
        issues.append("missing resources.limits.memory")

    return issues


def get_workload_hardening_findings(db: Session) -> Dict[str, Any]:
    """Per-container hardening findings across every pod in the cluster:
    privileged containers, containers not running as non-root, containers
    allowed to escalate privileges, and containers with no CPU/memory limits.
    """
    core_api = _core_v1_api(db)
    if core_api is None:
        return {"available": False, "error": "No cluster connected", "findings": []}

    try:
        pods = core_api.list_pod_for_all_namespaces()
    except ApiException as e:
        return {"available": False, "error": f"Error listing pods: {e.reason}", "findings": []}
    except Exception as e:
        return {"available": False, "error": str(e), "findings": []}

    findings: List[Dict[str, Any]] = []

    for pod in pods.items or []:
        namespace = pod.metadata.namespace
        pod_name = pod.metadata.name
        pod_security_context = pod.spec.security_context if pod.spec else None
        pod_run_as_non_root = (
            getattr(pod_security_context, "run_as_non_root", None)
            if pod_security_context
            else None
        )

        containers = list(pod.spec.containers or []) if pod.spec else []
        init_containers = list(pod.spec.init_containers or []) if pod.spec else []

        for container in containers + init_containers:
            issues = _container_hardening_issues(container, pod_run_as_non_root)
            if issues:
                findings.append(
                    {
                        "namespace": namespace,
                        "pod": pod_name,
                        "container": container.name,
                        "issues": issues,
                    }
                )

    return {"available": True, "findings": findings}


# --- Image vulnerabilities (trivy-operator) -----------------------------------

def is_trivy_operator_installed(db: Session) -> bool:
    comp = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == TRIVY_OPERATOR_COMPONENT_NAME)
        .filter(models.InfrastructureComponent.status == "installed")
        .first()
    )
    return comp is not None


def _normalize_severity(value: Optional[str]) -> str:
    upper = (value or "UNKNOWN").upper()
    return upper if upper in SEVERITY_ORDER else "UNKNOWN"


def get_image_vulnerabilities(
    db: Session, severity_threshold: str = DEFAULT_SEVERITY_THRESHOLD
) -> Dict[str, Any]:
    """Aggregated per-image vulnerability counts at/above `severity_threshold`,
    read from trivy-operator's `VulnerabilityReport` CRs.

    Explicitly distinguishes two states that must never be conflated:
      * no `images` entries at all -- no VulnerabilityReport CR exists for
        *any* image yet (scans pending, not "clean").
      * an `images` entry with `matching_vulnerability_count == 0` -- a report
        exists and the scan completed, but found nothing at/above the
        threshold for that image (actually clean, as of the last scan).
    """
    if not is_trivy_operator_installed(db):
        return {"available": False, "error": TRIVY_NOT_INSTALLED_MESSAGE, "images": []}

    custom_api = _custom_objects_api(db)
    if custom_api is None:
        return {"available": False, "error": "No cluster connected", "images": []}

    threshold = _normalize_severity(severity_threshold)
    if threshold == "UNKNOWN" and (severity_threshold or "").upper() != "UNKNOWN":
        threshold = DEFAULT_SEVERITY_THRESHOLD
    threshold_index = SEVERITY_ORDER.index(threshold)

    try:
        reports = custom_api.list_cluster_custom_object(
            group=TRIVY_GROUP, version=TRIVY_VERSION, plural=VULNERABILITY_REPORT_PLURAL,
        )
    except ApiException as e:
        if e.status == 404:
            return {
                "available": True,
                "severity_threshold": threshold,
                "images": [],
                "note": (
                    "No VulnerabilityReport CRD/CRs found -- trivy-operator is installed but "
                    "has not scanned any workloads yet (scan pending), not confirmed clean."
                ),
            }
        return {
            "available": False,
            "error": f"Error listing VulnerabilityReports: {e.reason}",
            "images": [],
        }
    except Exception as e:
        return {"available": False, "error": str(e), "images": []}

    items = (reports.get("items") if isinstance(reports, dict) else None) or []

    if not items:
        return {
            "available": True,
            "severity_threshold": threshold,
            "images": [],
            "note": (
                "No VulnerabilityReport CRs exist yet -- scans are pending for every "
                "workload; this is NOT the same as confirmed-clean."
            ),
        }

    images: Dict[str, Dict[str, Any]] = {}
    for report in items:
        metadata = report.get("metadata", {}) or {}
        report_spec = report.get("report", {}) or {}
        artifact = report_spec.get("artifact", {}) or {}

        image_repo = artifact.get("repository") or metadata.get("labels", {}).get(
            "trivy-operator.resource.name", "unknown-image"
        )
        tag = artifact.get("tag")
        image_key = f"{image_repo}:{tag}" if tag else str(image_repo)

        vulnerabilities = report_spec.get("vulnerabilities", []) or []
        matching = [
            v
            for v in vulnerabilities
            if SEVERITY_ORDER.index(_normalize_severity(v.get("severity"))) >= threshold_index
        ]

        entry = images.setdefault(
            image_key,
            {
                "image": image_key,
                "namespace": metadata.get("namespace"),
                "matching_vulnerability_count": 0,
                "vulnerabilities": [],
            },
        )
        entry["matching_vulnerability_count"] += len(matching)
        entry["vulnerabilities"].extend(
            {
                "vulnerability_id": v.get("vulnerabilityID"),
                "severity": v.get("severity"),
                "title": v.get("title"),
                "installed_version": v.get("installedVersion"),
                "fixed_version": v.get("fixedVersion"),
            }
            for v in matching
        )

    return {
        "available": True,
        "severity_threshold": threshold,
        "images": sorted(images.values(), key=lambda i: i["image"]),
        "note": (
            "Only images with an existing VulnerabilityReport CR are listed here. An image "
            "with matching_vulnerability_count == 0 has a completed scan report showing "
            "nothing at/above the threshold (clean) -- distinct from an image with no entry "
            "at all here, which has no report yet (scan pending)."
        ),
    }
