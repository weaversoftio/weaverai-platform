"""Security Center: Kubernetes permissions & isolation posture (static checks).

Read-only: every Kubernetes call here is a list/get. Findings are grouped in four
areas -- permissions (RBAC / ServiceAccounts), workloads (pod hardening, one
finding per workload+check after owner dedupe), exposure (Services, Ingress,
Gateway API) and network (NetworkPolicy analysis) -- and share one shape (see
``_finding``). Results from the last connectivity test
(``k8s_netprobe_service``) are merged in at read time.

An admin can *accept* a finding by fingerprint (``k8s_posture_acceptances``);
accepted findings stay listed but are excluded from the summary counts.

``snapshot(db)`` persists a result in ``k8s_posture_snapshots`` (last 10 kept)
and reports how many fingerprints are new since the previous snapshot; the SBOM
full scan calls it.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models
from app.services.cluster_service import get_current_cluster_info
from app.services.security_audit_service import CLUSTER_ADMIN_ROLE_NAME, _create_api_client

logger = logging.getLogger(__name__)

AREAS = ("permissions", "workloads", "exposure", "network")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
_SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}
_AREA_RANK = {a: i for i, a in enumerate(AREAS)}

SYSTEM_NAMESPACES = frozenset({"kube-system", "kube-public", "kube-node-lease"})
KUBEADM_BUILTIN_USERS = frozenset({"kube-apiserver-kubelet-client", "kubernetes-admin", "kubernetes-super-admin"})
NETPROBE_NAMESPACE_PREFIX = "weaverai-netprobe-"
FINGERPRINT_RE = re.compile(r"^[a-f0-9]{16}$")

CACHE_TTL_SECONDS = 60.0
SNAPSHOTS_KEPT = 10
_REQUEST_TIMEOUT = 30

GATEWAY_GROUP = "gateway.networking.k8s.io"
GATEWAY_VERSION = "v1"

_WILDCARD = "*"
_RBAC_GROUP = "rbac.authorization.k8s.io"


# --- shared helpers -------------------------------------------------------------------


def fingerprint(check: str, kind: str, namespace: Optional[str], name: str, detail_key: str = "") -> str:
    raw = "|".join([check, kind, namespace or "", name, detail_key])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _finding(
    check: str,
    area: str,
    severity: str,
    title: str,
    kind: str,
    namespace: Optional[str],
    name: str,
    detail: str,
    remediation: str,
    detail_key: str = "",
) -> Dict[str, Any]:
    return {
        "fingerprint": fingerprint(check, kind, namespace, name, detail_key),
        "check": check,
        "area": area,
        "severity": severity,
        "title": title,
        "resource": {"kind": kind, "namespace": namespace, "name": name},
        "detail": detail,
        "remediation": remediation,
        "accepted": False,
        "accepted_reason": None,
    }


def _md(obj: Any) -> Any:
    return getattr(obj, "metadata", None)


def _name(obj: Any) -> str:
    return str(getattr(_md(obj), "name", None) or "")


def _ns(obj: Any) -> Optional[str]:
    return getattr(_md(obj), "namespace", None)


def _labels(obj: Any) -> Dict[str, str]:
    return dict(getattr(_md(obj), "labels", None) or {})


def is_probe_namespace(namespace: Optional[str]) -> bool:
    return bool(namespace) and str(namespace).startswith(NETPROBE_NAMESPACE_PREFIX)


def skip_namespace(namespace: Optional[str], include_system: bool) -> bool:
    """The connectivity test's own temporary namespaces are always skipped; system
    namespaces only when ``include_system`` is off."""
    if is_probe_namespace(namespace):
        return True
    return (not include_system) and namespace in SYSTEM_NAMESPACES


def _join(items: Iterable[str], limit: int = 8) -> str:
    values = list(items)
    if len(values) > limit:
        return ", ".join(values[:limit]) + f" (+{len(values) - limit} more)"
    return ", ".join(values)


# --- label selectors + NetworkPolicy evaluation (shared with k8s_netprobe_service) -----


def selector_is_empty(selector: Any) -> bool:
    return not (getattr(selector, "match_labels", None) or getattr(selector, "match_expressions", None))


def selector_matches(selector: Any, labels: Dict[str, str]) -> bool:
    """Kubernetes LabelSelector semantics; an empty selector matches everything.
    Callers decide what an *absent* (None) selector means."""
    if selector is None:
        return True
    for key, value in (getattr(selector, "match_labels", None) or {}).items():
        if labels.get(key) != value:
            return False
    for expr in getattr(selector, "match_expressions", None) or []:
        key = getattr(expr, "key", None)
        op = getattr(expr, "operator", None)
        values = set(getattr(expr, "values", None) or [])
        if op == "In":
            if key not in labels or labels[key] not in values:
                return False
        elif op == "NotIn":
            if key in labels and labels[key] in values:
                return False
        elif op == "Exists":
            if key not in labels:
                return False
        elif op == "DoesNotExist":
            if key in labels:
                return False
        else:
            return False
    return True


def policy_types(policy: Any) -> List[str]:
    spec = getattr(policy, "spec", None)
    declared = getattr(spec, "policy_types", None)
    if declared:
        return list(declared)
    types = ["Ingress"]
    if getattr(spec, "egress", None):
        types.append("Egress")
    return types


def _policy_pod_selector(policy: Any) -> Any:
    return getattr(getattr(policy, "spec", None), "pod_selector", None)


def policy_selects(policy: Any, pod_labels: Dict[str, str]) -> bool:
    """Does this policy restrict *ingress* to a pod with these labels?"""
    if "Ingress" not in policy_types(policy):
        return False
    return selector_matches(_policy_pod_selector(policy), pod_labels)


def _ingress_rules(policy: Any) -> List[Any]:
    return list(getattr(getattr(policy, "spec", None), "ingress", None) or [])


def _rule_peers(rule: Any) -> List[Any]:
    return list(getattr(rule, "_from", None) or [])


def _is_any_cidr(cidr: Optional[str]) -> bool:
    if not cidr:
        return False
    try:
        return ipaddress.ip_network(cidr, strict=False).prefixlen == 0
    except ValueError:
        return False


def _ports_match(ports: Optional[Sequence[Any]], candidates: Set[Any], protocol: str) -> bool:
    if not ports:
        return True
    for p in ports:
        if (getattr(p, "protocol", None) or "TCP") != protocol:
            continue
        port = getattr(p, "port", None)
        if port is None:
            return True
        if isinstance(port, int):
            end = getattr(p, "end_port", None) or port
            if any(isinstance(c, int) and port <= c <= end for c in candidates):
                return True
        elif str(port) in {c for c in candidates if isinstance(c, str)}:
            return True
    return False


def _peer_admits(peer: Any, src_ns_labels: Dict[str, str], src_pod_labels: Dict[str, str]) -> bool:
    ip_block = getattr(peer, "ip_block", None)
    if ip_block is not None:
        return _is_any_cidr(getattr(ip_block, "cidr", None))
    ns_sel = getattr(peer, "namespace_selector", None)
    if ns_sel is None:
        # podSelector alone = pods in the policy's own namespace; the probe never is.
        return False
    if not selector_matches(ns_sel, src_ns_labels):
        return False
    pod_sel = getattr(peer, "pod_selector", None)
    return pod_sel is None or selector_matches(pod_sel, src_pod_labels)


def ingress_allowed(
    policies: Iterable[Any],
    pod_labels: Dict[str, str],
    port_candidates: Set[Any],
    src_ns_labels: Dict[str, str],
    src_pod_labels: Dict[str, str],
    protocol: str = "TCP",
) -> bool:
    """Simplified NetworkPolicy ingress evaluation for a source pod in *another*
    namespace. ``policies`` are the policies of the target pod's namespace;
    ``port_candidates`` holds the target container port number and/or name."""
    selecting = [p for p in policies if policy_selects(p, pod_labels)]
    if not selecting:
        return True
    for policy in selecting:
        for rule in _ingress_rules(policy):
            if not _ports_match(getattr(rule, "ports", None), port_candidates, protocol):
                continue
            peers = _rule_peers(rule)
            if not peers:
                return True
            if any(_peer_admits(peer, src_ns_labels, src_pod_labels) for peer in peers):
                return True
    return False


# --- cluster access ---------------------------------------------------------------------


@dataclass
class ClusterApis:
    key: str
    core: Any
    rbac: Any
    networking: Any
    batch: Any
    custom: Any


def build_apis(db: Session) -> Optional[ClusterApis]:
    info = get_current_cluster_info(db)
    if not info:
        return None
    api_client = _create_api_client(info)
    return ClusterApis(
        key=info["api_url"],
        core=client.CoreV1Api(api_client),
        rbac=client.RbacAuthorizationV1Api(api_client),
        networking=client.NetworkingV1Api(api_client),
        batch=client.BatchV1Api(api_client),
        custom=client.CustomObjectsApi(api_client),
    )


def _safe_items(errors: List[str], label: str, fn: Callable[..., Any]) -> List[Any]:
    try:
        return list(fn(_request_timeout=_REQUEST_TIMEOUT).items or [])
    except ApiException as e:
        errors.append(f"Could not list {label}: {e.status} {e.reason}")
    except Exception as e:
        errors.append(f"Could not list {label}: {type(e).__name__}")
    return []


def _safe_custom(errors: List[str], apis: ClusterApis, plural: str) -> List[Dict[str, Any]]:
    """Gateway API objects are optional: a missing CRD (404) is skipped silently."""
    try:
        result = apis.custom.list_cluster_custom_object(
            group=GATEWAY_GROUP, version=GATEWAY_VERSION, plural=plural, _request_timeout=_REQUEST_TIMEOUT
        )
    except ApiException as e:
        if e.status != 404:
            errors.append(f"Could not list {plural}: {e.status} {e.reason}")
        return []
    except Exception as e:
        errors.append(f"Could not list {plural}: {type(e).__name__}")
        return []
    items = result.get("items") if isinstance(result, dict) else None
    return [i for i in (items or []) if isinstance(i, dict)]


@dataclass
class Inventory:
    namespaces: List[Any]
    pods: List[Any]
    service_accounts: List[Any]
    services: List[Any]
    jobs: List[Any]
    cluster_roles: List[Any]
    roles: List[Any]
    cluster_role_bindings: List[Any]
    role_bindings: List[Any]
    network_policies: List[Any]
    ingresses: List[Any]
    http_routes: List[Dict[str, Any]]
    gateways: List[Dict[str, Any]]


def load_inventory(apis: ClusterApis, errors: List[str]) -> Inventory:
    return Inventory(
        namespaces=_safe_items(errors, "namespaces", apis.core.list_namespace),
        pods=_safe_items(errors, "pods", apis.core.list_pod_for_all_namespaces),
        service_accounts=_safe_items(errors, "service accounts", apis.core.list_service_account_for_all_namespaces),
        services=_safe_items(errors, "services", apis.core.list_service_for_all_namespaces),
        jobs=_safe_items(errors, "jobs", apis.batch.list_job_for_all_namespaces),
        cluster_roles=_safe_items(errors, "ClusterRoles", apis.rbac.list_cluster_role),
        roles=_safe_items(errors, "Roles", apis.rbac.list_role_for_all_namespaces),
        cluster_role_bindings=_safe_items(errors, "ClusterRoleBindings", apis.rbac.list_cluster_role_binding),
        role_bindings=_safe_items(errors, "RoleBindings", apis.rbac.list_role_binding_for_all_namespaces),
        network_policies=_safe_items(
            errors, "NetworkPolicies", apis.networking.list_network_policy_for_all_namespaces
        ),
        ingresses=_safe_items(errors, "Ingresses", apis.networking.list_ingress_for_all_namespaces),
        http_routes=_safe_custom(errors, apis, "httproutes"),
        gateways=_safe_custom(errors, apis, "gateways"),
    )


# --- permissions ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Subject:
    kind: str
    name: str
    namespace: Optional[str]

    @property
    def is_system(self) -> bool:
        # kubeadm's own bootstrap identities exist on every kubeadm/kind cluster.
        if self.name.startswith(("system:", "kubeadm:")) or self.name in KUBEADM_BUILTIN_USERS:
            return True
        return self.kind == "ServiceAccount" and self.namespace in SYSTEM_NAMESPACES

    @property
    def label(self) -> str:
        if self.namespace:
            return f"{self.kind} {self.namespace}/{self.name}"
        return f"{self.kind} {self.name}"


@dataclass
class _Binding:
    kind: str  # ClusterRoleBinding | RoleBinding
    name: str
    namespace: Optional[str]
    role_kind: str
    role_name: str
    subjects: List[_Subject]

    @property
    def label(self) -> str:
        where = f" in {self.namespace}" if self.namespace else ""
        return f"{self.kind}/{self.name}{where} → {self.role_kind}/{self.role_name}"

    @property
    def role_key(self) -> Tuple[str, Optional[str], str]:
        return (self.role_kind, self.namespace if self.role_kind == "Role" else None, self.role_name)


def _bindings(inv: Inventory) -> List[_Binding]:
    out: List[_Binding] = []
    for kind, items in (("ClusterRoleBinding", inv.cluster_role_bindings), ("RoleBinding", inv.role_bindings)):
        for b in items:
            ref = getattr(b, "role_ref", None)
            if ref is None:
                continue
            ns = _ns(b) if kind == "RoleBinding" else None
            subjects = [
                _Subject(
                    kind=str(getattr(s, "kind", "") or ""),
                    name=str(getattr(s, "name", "") or ""),
                    namespace=(getattr(s, "namespace", None) or ns)
                    if getattr(s, "kind", None) == "ServiceAccount"
                    else None,
                )
                for s in (getattr(b, "subjects", None) or [])
            ]
            out.append(
                _Binding(
                    kind=kind,
                    name=_name(b),
                    namespace=ns,
                    role_kind=str(getattr(ref, "kind", "") or ""),
                    role_name=str(getattr(ref, "name", "") or ""),
                    subjects=subjects,
                )
            )
    return out


def _visible_subjects(binding: _Binding, include_system: bool) -> List[_Subject]:
    if include_system:
        return list(binding.subjects)
    if binding.namespace in SYSTEM_NAMESPACES:
        return []
    return [s for s in binding.subjects if not s.is_system]


def _rule_grants(rule: Any, verbs: Set[str], resource: str, group: str) -> Set[str]:
    rule_groups = set(getattr(rule, "api_groups", None) or [])
    rule_resources = set(getattr(rule, "resources", None) or [])
    rule_verbs = set(getattr(rule, "verbs", None) or [])
    if _WILDCARD not in rule_groups and group not in rule_groups:
        return set()
    if _WILDCARD not in rule_resources and resource not in rule_resources:
        return set()
    if _WILDCARD in rule_verbs:
        return set(verbs)
    return rule_verbs & verbs


def _rule_is_wildcard(rule: Any) -> bool:
    return any(
        _WILDCARD in (getattr(rule, attr, None) or []) for attr in ("verbs", "resources", "api_groups")
    )


def _rule_is_full_wildcard(rule: Any) -> bool:
    return all(_WILDCARD in (getattr(rule, attr, None) or []) for attr in ("verbs", "resources", "api_groups"))


def _describe_rule(rule: Any) -> str:
    verbs = ",".join(getattr(rule, "verbs", None) or []) or "-"
    resources = ",".join(getattr(rule, "resources", None) or []) or "-"
    groups = ",".join(g or "core" for g in (getattr(rule, "api_groups", None) or [])) or "-"
    return f"{verbs} on {resources} ({groups})"


_ESCALATION_GRANTS: Tuple[Tuple[Set[str], str, str], ...] = (
    ({"escalate", "bind"}, "roles", _RBAC_GROUP),
    ({"escalate", "bind"}, "clusterroles", _RBAC_GROUP),
    ({"impersonate"}, "users", ""),
    ({"impersonate"}, "groups", ""),
    ({"impersonate"}, "serviceaccounts", ""),
    ({"create"}, "pods/exec", ""),
    ({"create"}, "serviceaccounts/token", ""),
    ({"get", "create", _WILDCARD}, "nodes/proxy", ""),
)


def _permission_findings(inv: Inventory, include_system: bool) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    bindings = _bindings(inv)

    role_rules: Dict[Tuple[str, Optional[str], str], List[Any]] = {}
    for r in inv.cluster_roles:
        role_rules[("ClusterRole", None, _name(r))] = list(getattr(r, "rules", None) or [])
    for r in inv.roles:
        role_rules[("Role", _ns(r), _name(r))] = list(getattr(r, "rules", None) or [])

    by_role: Dict[Tuple[str, Optional[str], str], List[_Binding]] = {}
    for b in bindings:
        by_role.setdefault(b.role_key, []).append(b)

    # rbac-cluster-admin
    for b in bindings:
        if b.role_kind != "ClusterRole" or b.role_name != CLUSTER_ADMIN_ROLE_NAME:
            continue
        for s in _visible_subjects(b, include_system):
            if b.kind == "RoleBinding":
                severity = "HIGH"
                title = f"{s.kind} has full admin rights in its namespace"
                scope = f"namespace {b.namespace}"
            else:
                severity = "CRITICAL" if (s.kind in ("ServiceAccount", "Group") and not s.is_system) else "HIGH"
                title = f"{s.kind} has full cluster-admin access"
                scope = "all namespaces"
            findings.append(
                _finding(
                    "rbac-cluster-admin", "permissions", severity, title, s.kind, s.namespace, s.name,
                    f"{b.label}: every verb on every resource ({scope})",
                    "Bind a narrower Role/ClusterRole that grants only what this subject uses; "
                    "keep cluster-admin for break-glass humans.",
                    detail_key=f"{b.kind}/{b.namespace or ''}/{b.name}",
                )
            )

    # rbac-wildcard
    roles: List[Tuple[str, Optional[str], str]] = sorted(role_rules.keys(), key=lambda k: (k[0], k[1] or "", k[2]))
    for key in roles:
        kind, ns, name = key
        if name == CLUSTER_ADMIN_ROLE_NAME and kind == "ClusterRole":
            continue
        if not include_system and (name.startswith("system:") or ns in SYSTEM_NAMESPACES or is_probe_namespace(ns)):
            continue
        wildcard_rules = [r for r in role_rules[key] if _rule_is_wildcard(r)]
        if not wildcard_rules:
            continue
        binders = by_role.get(key, [])
        visible = [(b, s) for b in binders for s in _visible_subjects(b, include_system)]
        rules_text = "; ".join(_describe_rule(r) for r in wildcard_rules[:3])
        if visible:
            findings.append(
                _finding(
                    "rbac-wildcard", "permissions", "HIGH", "Role with wildcard (*) permissions is in use",
                    kind, ns, name,
                    f"{kind}/{name} grants {rules_text}; bound to {_join(s.label for _, s in visible)}",
                    "Replace the * entries with the specific verbs, resources and API groups the "
                    "bound subjects need.",
                )
            )
        elif not binders:
            findings.append(
                _finding(
                    "rbac-wildcard", "permissions", "LOW", "Unused role grants wildcard (*) permissions",
                    kind, ns, name,
                    f"{kind}/{name} grants {rules_text}; not bound to anything",
                    "Delete the role if nothing needs it, or narrow it before binding it.",
                )
            )

    # rbac-secrets-access + rbac-escalation (per binding and subject)
    for b in bindings:
        if b.role_kind == "ClusterRole" and b.role_name == CLUSTER_ADMIN_ROLE_NAME:
            continue  # covered by rbac-cluster-admin
        subjects = _visible_subjects(b, include_system)
        if not subjects:
            continue
        rules = [r for r in role_rules.get(b.role_key, []) if not _rule_is_full_wildcard(r)]
        cluster_wide = b.kind == "ClusterRoleBinding"

        secret_verbs: Set[str] = set()
        for r in rules:
            if getattr(r, "resource_names", None):
                continue  # limited to named Secrets
            secret_verbs |= _rule_grants(r, {"get", "list", "watch"}, "secrets", "")
        if secret_verbs:
            verbs = ",".join(v for v in ("get", "list", "watch") if v in secret_verbs)
            scope = "all namespaces" if cluster_wide else f"namespace {b.namespace}"
            for s in subjects:
                title = (
                    f"{s.kind} can read every Secret in the cluster"
                    if cluster_wide
                    else f"{s.kind} can read Secrets in its namespace"
                )
                findings.append(
                    _finding(
                        "rbac-secrets-access", "permissions", "HIGH" if cluster_wide else "MEDIUM", title,
                        s.kind, s.namespace, s.name,
                        f"{b.label}: {verbs} secrets ({scope})",
                        "Grant get on specific Secrets with resourceNames, or mount the Secrets the "
                        "workload needs instead of reading them through the API.",
                        detail_key=f"{b.kind}/{b.namespace or ''}/{b.name}",
                    )
                )

        escalations: List[str] = []
        for verbs_wanted, resource, group in _ESCALATION_GRANTS:
            matched: Set[str] = set()
            for r in rules:
                matched |= _rule_grants(r, verbs_wanted, resource, group)
            if matched:
                escalations.append(f"{','.join(sorted(matched))} {resource}")
        if escalations:
            for s in subjects:
                findings.append(
                    _finding(
                        "rbac-escalation", "permissions", "HIGH", f"{s.kind} can escalate its own privileges",
                        s.kind, s.namespace, s.name,
                        f"{b.label}: {_join(escalations)}",
                        "Remove escalate/bind/impersonate, pods/exec, serviceaccounts/token and "
                        "nodes/proxy unless this subject is a trusted controller.",
                        detail_key=f"{b.kind}/{b.namespace or ''}/{b.name}",
                    )
                )

    return findings


# --- workloads --------------------------------------------------------------------------


@dataclass
class Workload:
    kind: str
    namespace: str
    name: str
    pod: Any


def _job_owners(inv: Inventory) -> Dict[Tuple[str, str], Tuple[str, str]]:
    owners: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for job in inv.jobs:
        for ref in getattr(_md(job), "owner_references", None) or []:
            if getattr(ref, "kind", None) == "CronJob":
                owners[(_ns(job) or "", _name(job))] = ("CronJob", str(ref.name))
    return owners


def workload_of(pod: Any, job_owners: Dict[Tuple[str, str], Tuple[str, str]]) -> Tuple[str, str]:
    refs = list(getattr(_md(pod), "owner_references", None) or [])
    ref = next((r for r in refs if getattr(r, "controller", False)), refs[0] if refs else None)
    if ref is None:
        return ("Pod", _name(pod))
    kind, name = str(getattr(ref, "kind", "") or "Pod"), str(getattr(ref, "name", "") or _name(pod))
    if kind == "ReplicaSet":
        pod_hash = _labels(pod).get("pod-template-hash")
        if pod_hash and name.endswith("-" + pod_hash):
            return ("Deployment", name[: -(len(pod_hash) + 1)])
        return ("ReplicaSet", name)
    if kind == "Job":
        return job_owners.get((_ns(pod) or "", name), ("Job", name))
    return (kind, name)


def workloads(inv: Inventory, include_system: bool) -> List[Workload]:
    owners = _job_owners(inv)
    seen: Dict[Tuple[str, str, str], Workload] = {}
    for pod in inv.pods:
        ns = _ns(pod) or ""
        if skip_namespace(ns, include_system):
            continue
        kind, name = workload_of(pod, owners)
        key = (ns, kind, name)
        current = seen.get(key)
        phase = getattr(getattr(pod, "status", None), "phase", None)
        if current is None:
            seen[key] = Workload(kind, ns, name, pod)
        elif phase == "Running" and getattr(getattr(current.pod, "status", None), "phase", None) != "Running":
            current.pod = pod  # prefer a live pod as the representative
    return sorted(seen.values(), key=lambda w: (w.namespace, w.kind, w.name))


def _containers(pod: Any) -> List[Any]:
    spec = getattr(pod, "spec", None)
    return list(getattr(spec, "containers", None) or []) + list(getattr(spec, "init_containers", None) or [])


_CRITICAL_HOSTPATHS = ("/var/run/docker.sock", "/run/docker.sock", "/run/containerd", "/var/run/containerd",
                       "/etc", "/var/lib/kubelet")
_DANGEROUS_CAPS = {"SYS_ADMIN", "NET_ADMIN", "SYS_PTRACE", "ALL"}


def _hostpath_is_critical(path: str) -> bool:
    clean = "/" + path.strip("/") if path.strip("/") else "/"
    if clean == "/":
        return True
    return any(clean == p or clean.startswith(p + "/") for p in _CRITICAL_HOSTPATHS)


def _effective(container_sc: Any, pod_sc: Any, attr: str) -> Any:
    value = getattr(container_sc, attr, None) if container_sc is not None else None
    if value is None and pod_sc is not None:
        value = getattr(pod_sc, attr, None)
    return value


def _workload_findings(wls: List[Workload]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []

    def add(w: Workload, check: str, severity: str, title: str, detail: str, remediation: str) -> None:
        findings.append(_finding(check, "workloads", severity, title, w.kind, w.namespace, w.name, detail, remediation))

    for w in wls:
        spec = getattr(w.pod, "spec", None)
        pod_sc = getattr(spec, "security_context", None)
        containers = _containers(w.pod)

        privileged = [c.name for c in containers if getattr(getattr(c, "security_context", None), "privileged", None)]
        if privileged:
            add(w, "pod-privileged", "CRITICAL", "Privileged container (full access to the node)",
                f"privileged: true in {_join(privileged)}",
                "Remove privileged: true; grant only the specific capability the container needs.")

        host_ns = [label for attr, label in (("host_network", "hostNetwork"), ("host_pid", "hostPID"),
                                             ("host_ipc", "hostIPC")) if getattr(spec, attr, None)]
        if host_ns:
            add(w, "pod-host-namespaces", "HIGH", "Shares the node's network or process namespaces",
                f"{_join(host_ns)}: true",
                "Drop hostNetwork/hostPID/hostIPC unless this is a node-level agent that needs it.")

        host_paths: List[Tuple[str, str]] = []
        for v in getattr(spec, "volumes", None) or []:
            hp = getattr(v, "host_path", None)
            if hp is not None and getattr(hp, "path", None):
                host_paths.append((str(v.name), str(hp.path)))
        if host_paths:
            critical = any(_hostpath_is_critical(p) for _, p in host_paths)
            add(w, "pod-hostpath", "CRITICAL" if critical else "HIGH",
                "Mounts a sensitive node path" if critical else "Mounts a directory from the node",
                "hostPath " + _join(f"{n}={p}" for n, p in host_paths),
                "Use a PersistentVolumeClaim, ConfigMap or emptyDir instead of hostPath.")

        caps: List[str] = []
        for c in containers:
            added = getattr(getattr(getattr(c, "security_context", None), "capabilities", None), "add", None) or []
            bad = sorted({str(a).upper().removeprefix("CAP_") for a in added} & _DANGEROUS_CAPS)
            if bad:
                caps.append(f"{c.name} (+{','.join(bad)})")
        if caps:
            add(w, "pod-capabilities", "HIGH", "Container adds powerful Linux capabilities", _join(caps),
                "Drop SYS_ADMIN/NET_ADMIN/SYS_PTRACE/ALL from capabilities.add.")

        root: List[str] = []
        escalation: List[str] = []
        no_limits: List[str] = []
        writable: List[str] = []
        for c in containers:
            sc = getattr(c, "security_context", None)
            non_root = _effective(sc, pod_sc, "run_as_non_root")
            run_as_user = _effective(sc, pod_sc, "run_as_user")
            if non_root is not True and not (isinstance(run_as_user, int) and run_as_user > 0):
                root.append(c.name)
            if getattr(sc, "allow_privilege_escalation", None) is not False:
                escalation.append(c.name)
            limits = getattr(getattr(c, "resources", None), "limits", None) or {}
            if "cpu" not in limits or "memory" not in limits:
                no_limits.append(c.name)
            if getattr(sc, "read_only_root_filesystem", None) is not True:
                writable.append(c.name)
        if root:
            add(w, "pod-root", "MEDIUM", "Containers may run as root", f"runAsNonRoot not true: {_join(root)}",
                "Set securityContext.runAsNonRoot: true with a non-zero runAsUser.")
        if escalation:
            add(w, "pod-privilege-escalation", "LOW", "Containers can gain more privileges",
                f"allowPrivilegeEscalation not false: {_join(escalation)}",
                "Set securityContext.allowPrivilegeEscalation: false.")
        if no_limits:
            add(w, "pod-no-limits", "LOW", "Containers have no CPU/memory limits",
                f"missing resources.limits: {_join(no_limits)}",
                "Set resources.limits.cpu and resources.limits.memory.")
        if writable:
            add(w, "pod-writable-rootfs", "LOW", "Containers have a writable root filesystem",
                f"readOnlyRootFilesystem not true: {_join(writable)}",
                "Set securityContext.readOnlyRootFilesystem: true and mount an emptyDir for scratch paths.")
    return findings


def _service_account_findings(inv: Inventory, wls: List[Workload]) -> List[Dict[str, Any]]:
    bound: Set[Tuple[str, str]] = set()
    for b in _bindings(inv):
        for s in b.subjects:
            if s.kind == "ServiceAccount" and s.namespace:
                bound.add((s.namespace, s.name))
    sa_automount: Dict[Tuple[str, str], Optional[bool]] = {
        (_ns(sa) or "", _name(sa)): getattr(sa, "automount_service_account_token", None) for sa in inv.service_accounts
    }

    findings: List[Dict[str, Any]] = []
    for w in wls:
        spec = getattr(w.pod, "spec", None)
        sa = getattr(spec, "service_account_name", None) or "default"
        key = (w.namespace, sa)
        if sa == "default" and key in bound:
            findings.append(
                _finding(
                    "sa-default-used", "permissions", "MEDIUM",
                    "Workload uses the default ServiceAccount, which has extra permissions",
                    w.kind, w.namespace, w.name,
                    f"serviceAccountName: default; ServiceAccount {w.namespace}/default has RBAC bindings",
                    "Give the workload its own ServiceAccount and remove the bindings from default.",
                )
            )
        automount = getattr(spec, "automount_service_account_token", None)
        if automount is None:
            automount = sa_automount.get(key)
        if automount is not False and key not in bound:
            findings.append(
                _finding(
                    "sa-token-automount", "permissions", "LOW", "Workload mounts an API token it doesn't need",
                    w.kind, w.namespace, w.name,
                    f"ServiceAccount {w.namespace}/{sa} has no RBAC bindings, but its token is mounted",
                    "Set automountServiceAccountToken: false on the pod or its ServiceAccount.",
                )
            )
    return findings


# --- exposure ---------------------------------------------------------------------------

_SENSITIVE_NAMES: Tuple[Tuple[str, str], ...] = (
    ("vllm", "vLLM model API"),
    ("ollama", "Ollama model API"),
    ("llama", "llama.cpp model API"),
    ("text-generation-inference", "TGI model API"),
    ("triton", "Triton inference server"),
    ("litellm", "LiteLLM gateway"),
    ("kubernetes-dashboard", "Kubernetes Dashboard"),
    ("headlamp", "Headlamp"),
    ("alertmanager", "Alertmanager"),
    ("prometheus", "Prometheus"),
    ("grafana", "Grafana"),
    ("n8n", "n8n"),
    ("jupyter", "Jupyter"),
    ("langfuse", "Langfuse"),
)
_SENSITIVE_TOKENS = {"tgi": "TGI model API"}
_SENSITIVE_PORTS = {11434: "Ollama model API", 9090: "Prometheus", 3903: "Garage admin API"}
_SENSITIVE_PATHS = (("/admin", "Admin endpoint"), ("/metrics", "Metrics endpoint"))


def sensitive_match(name: Optional[str], ports: Iterable[Any] = (), path: Optional[str] = None) -> Optional[str]:
    """Heuristic: does this service/port/path look like an admin or model endpoint?
    Returns a human label, or None."""
    lowered = (name or "").lower()
    for needle, label in _SENSITIVE_NAMES:
        if needle in lowered:
            return label
    tokens = set(re.split(r"[-_.]", lowered))
    for token, label in _SENSITIVE_TOKENS.items():
        if token in tokens:
            return label
    port_values = [p for p in ports if p is not None]
    if "minio" in lowered and ("console" in lowered or any(p == 9001 or "console" in str(p).lower()
                                                            for p in port_values)):
        return "MinIO console"
    for p in port_values:
        if isinstance(p, int) and p in _SENSITIVE_PORTS:
            return _SENSITIVE_PORTS[p]
    if path:
        clean = "/" + path.strip().strip("/").lower()
        for prefix, label in _SENSITIVE_PATHS:
            if clean == prefix or clean.startswith(prefix + "/"):
                return label
    return None


_ROUTE_REMEDIATION = (
    "Put this behind SSO (Keycloak) or remove the public route; model and admin APIs should "
    "only be reachable inside the cluster."
)


def _is_internal_host(host: Optional[str]) -> bool:
    h = (host or "").lower()
    return h.endswith(".svc") or h.endswith(".cluster.local") or h in ("localhost",)


def _service_ports(svc: Any) -> List[Any]:
    values: List[Any] = []
    for p in getattr(getattr(svc, "spec", None), "ports", None) or []:
        values.extend([getattr(p, "port", None), getattr(p, "target_port", None), getattr(p, "name", None)])
    return [v for v in values if v is not None]


def _exposure_findings(inv: Inventory, include_system: bool) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    services: Dict[Tuple[str, str], Any] = {(_ns(s) or "", _name(s)): s for s in inv.services}

    for svc in inv.services:
        ns = _ns(svc) or ""
        if skip_namespace(ns, include_system):
            continue
        spec = getattr(svc, "spec", None)
        svc_type = getattr(spec, "type", None) or "ClusterIP"
        if svc_type not in ("LoadBalancer", "NodePort"):
            continue
        label = sensitive_match(_name(svc), _service_ports(svc))
        ports = []
        for p in getattr(spec, "ports", None) or []:
            text = f"{getattr(p, 'port', '?')}/{getattr(p, 'protocol', None) or 'TCP'}"
            if getattr(p, "node_port", None):
                text += f" (nodePort {p.node_port})"
            ports.append(text)
        lb = getattr(getattr(getattr(svc, "status", None), "load_balancer", None), "ingress", None) or []
        external = [getattr(i, "ip", None) or getattr(i, "hostname", None) for i in lb]
        detail = f"{svc_type} {ns}/{_name(svc)}: ports {_join(ports) or '-'}"
        if any(external):
            detail += f"; external {_join(e for e in external if e)}"
        findings.append(
            _finding(
                "svc-external", "exposure", "HIGH" if label else "MEDIUM",
                f"{label} is exposed outside the cluster" if label else "Service is exposed outside the cluster",
                "Service", ns, _name(svc), detail,
                _ROUTE_REMEDIATION if label else
                "Use a ClusterIP Service behind the gateway, or restrict loadBalancerSourceRanges; "
                "NodePorts are open on every node.",
            )
        )

    def backend_label(ns: str, svc_name: str, port: Any, path: Optional[str]) -> Optional[str]:
        svc = services.get((ns, svc_name))
        ports: List[Any] = [port] + (_service_ports(svc) if svc is not None and port is None else [])
        return sensitive_match(svc_name, ports, path)

    # Ingress
    for ing in inv.ingresses:
        ns = _ns(ing) or ""
        if skip_namespace(ns, include_system):
            continue
        spec = getattr(ing, "spec", None)
        entries: List[Tuple[str, str, str, Any]] = []  # host, path, svc, port
        default = getattr(getattr(spec, "default_backend", None), "service", None)
        if default is not None:
            port_obj = getattr(default, "port", None)
            entries.append(("*", "/", str(default.name),
                            getattr(port_obj, "number", None) or getattr(port_obj, "name", None)))
        hosts: Set[str] = set()
        for rule in getattr(spec, "rules", None) or []:
            host = getattr(rule, "host", None) or "*"
            hosts.add(host)
            for p in getattr(getattr(rule, "http", None), "paths", None) or []:
                backend = getattr(getattr(p, "backend", None), "service", None)
                if backend is None:
                    continue
                port_obj = getattr(backend, "port", None)
                entries.append((host, getattr(p, "path", None) or "/", str(backend.name),
                                getattr(port_obj, "number", None) or getattr(port_obj, "name", None)))
        grouped: Dict[Tuple[str, Any], Tuple[str, List[str]]] = {}
        for host, path, svc_name, port in entries:
            label = backend_label(ns, svc_name, port, path)
            if label:
                grouped.setdefault((svc_name, port), (label, []))[1].append(f"{host}{path}")
        for (svc_name, port), (label, routes) in sorted(grouped.items(), key=lambda kv: str(kv[0])):
            findings.append(
                _finding(
                    "route-sensitive", "exposure", "HIGH", f"{label} is published on a public route",
                    "Ingress", ns, _name(ing), f"{_join(routes)} → {svc_name}:{port if port is not None else '-'}",
                    _ROUTE_REMEDIATION, detail_key=f"{svc_name}:{port}",
                )
            )
        tls = list(getattr(spec, "tls", None) or [])
        covered: Set[str] = set()
        covers_all = False
        for t in tls:
            t_hosts = getattr(t, "hosts", None) or []
            if not t_hosts:
                covers_all = True
            covered.update(t_hosts)
        plain = sorted(h for h in hosts if not _is_internal_host(h) and not covers_all and h not in covered)
        if plain:
            findings.append(
                _finding(
                    "route-no-tls", "exposure", "MEDIUM", "Public route without TLS", "Ingress", ns, _name(ing),
                    f"no TLS for {_join(plain)}",
                    "Add a tls section (e.g. a cert-manager certificate) or redirect HTTP to HTTPS.",
                )
            )

    # Gateway API: HTTPRoutes
    for route in inv.http_routes:
        md = route.get("metadata") or {}
        ns = str(md.get("namespace") or "")
        if skip_namespace(ns, include_system):
            continue
        spec = route.get("spec") or {}
        hostnames = [str(h) for h in (spec.get("hostnames") or [])] or ["*"]
        if all(_is_internal_host(h) for h in hostnames):
            continue
        grouped_routes: Dict[Tuple[str, str, Any], Tuple[str, List[str]]] = {}
        for rule in spec.get("rules") or []:
            paths = [
                str(((m or {}).get("path") or {}).get("value") or "/") for m in (rule.get("matches") or [])
            ] or ["/"]
            for ref in rule.get("backendRefs") or []:
                if (ref.get("kind") or "Service") != "Service":
                    continue
                svc_name = str(ref.get("name") or "")
                svc_ns = str(ref.get("namespace") or ns)
                port = ref.get("port")
                for path in paths:
                    label = backend_label(svc_ns, svc_name, port, path)
                    if label:
                        grouped_routes.setdefault((svc_ns, svc_name, port), (label, []))[1].extend(
                            f"{h}{path}" for h in hostnames
                        )
        for (svc_ns, svc_name, port), (label, routes) in sorted(grouped_routes.items(), key=lambda kv: str(kv[0])):
            target = svc_name if svc_ns == ns else f"{svc_ns}/{svc_name}"
            findings.append(
                _finding(
                    "route-sensitive", "exposure", "HIGH", f"{label} is published on a public route",
                    "HTTPRoute", ns, str(md.get("name") or ""),
                    f"{_join(sorted(set(routes)))} → {target}:{port if port is not None else '-'}",
                    _ROUTE_REMEDIATION, detail_key=f"{svc_ns}/{svc_name}:{port}",
                )
            )

    # Gateway API: plain-HTTP listeners without a matching HTTPS listener
    for gw in inv.gateways:
        md = gw.get("metadata") or {}
        ns = str(md.get("namespace") or "")
        if skip_namespace(ns, include_system):
            continue
        listeners = [lst for lst in ((gw.get("spec") or {}).get("listeners") or []) if isinstance(lst, dict)]
        secure_hosts = {lst.get("hostname") for lst in listeners if str(lst.get("protocol") or "").upper()
                        in ("HTTPS", "TLS")}
        plain_listeners: List[Dict[str, Any]] = [
            lst for lst in listeners
            if str(lst.get("protocol") or "").upper() == "HTTP"
            and lst.get("hostname") not in secure_hosts
            and not _is_internal_host(lst.get("hostname"))
        ]
        if plain_listeners:
            findings.append(
                _finding(
                    "route-no-tls", "exposure", "MEDIUM", "Public route without TLS", "Gateway", ns,
                    str(md.get("name") or ""),
                    "HTTP listener " + _join(f"{lst.get('name')} ({lst.get('hostname') or '*'}:{lst.get('port')})"
                                             for lst in plain_listeners),
                    "Add an HTTPS listener with a certificate for the same hostname and redirect HTTP to it.",
                )
            )
    return findings


# --- network ----------------------------------------------------------------------------


def _network_findings(inv: Inventory, wls: List[Workload], include_system: bool) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    policies_by_ns: Dict[str, List[Any]] = {}
    for p in inv.network_policies:
        policies_by_ns.setdefault(_ns(p) or "", []).append(p)

    for ns_obj in inv.namespaces:
        ns = _name(ns_obj)
        if skip_namespace(ns, include_system):
            continue
        policies = policies_by_ns.get(ns, [])
        if not policies:
            findings.append(
                _finding(
                    "np-none", "network", "MEDIUM", "Namespace has no NetworkPolicy", "Namespace", None, ns,
                    "No NetworkPolicy objects, so every pod here accepts traffic from anywhere in the cluster. "
                    "This alone says nothing about whether the CNI enforces policies; run the connectivity test.",
                    "Add a default-deny ingress policy, then allow only the callers each workload needs.",
                )
            )
            continue
        has_default_deny = any(
            "Ingress" in policy_types(p)
            and selector_is_empty(_policy_pod_selector(p))
            and not _ingress_rules(p)
            for p in policies
        )
        if not has_default_deny:
            findings.append(
                _finding(
                    "np-no-default-deny", "network", "LOW", "Namespace has no default-deny ingress policy",
                    "Namespace", None, ns,
                    f"{len(policies)} NetworkPolicy object(s), none with podSelector {{}} and no ingress rules",
                    "Add a policy with podSelector: {} and policyTypes: [Ingress] and no rules.",
                )
            )

    for ns, policies in sorted(policies_by_ns.items()):
        if skip_namespace(ns, include_system):
            continue
        for p in policies:
            if "Ingress" not in policy_types(p):
                continue
            reasons: List[str] = []
            for rule in _ingress_rules(p):
                peers = _rule_peers(rule)
                ports = ",".join(str(getattr(pp, "port", None) or "*") for pp in (getattr(rule, "ports", None) or []))
                suffix = f" (ports {ports})" if ports else ""
                if not peers:
                    reasons.append("a rule with no 'from' (any source)" + suffix)
                    continue
                for peer in peers:
                    ip_block = getattr(peer, "ip_block", None)
                    if ip_block is not None and _is_any_cidr(getattr(ip_block, "cidr", None)):
                        reasons.append(f"ipBlock {ip_block.cidr}{suffix}")
                    ns_sel = getattr(peer, "namespace_selector", None)
                    pod_sel = getattr(peer, "pod_selector", None)
                    if ns_sel is not None and selector_is_empty(ns_sel) and (pod_sel is None or selector_is_empty(pod_sel)):
                        reasons.append("namespaceSelector: {}" + suffix)
            if reasons:
                findings.append(
                    _finding(
                        "np-allow-all-namespaces", "network", "MEDIUM",
                        "NetworkPolicy admits traffic from every namespace", "NetworkPolicy", ns, _name(p),
                        "ingress from " + _join(sorted(set(reasons))),
                        "Replace namespaceSelector: {} / 0.0.0.0/0 with the specific namespaces "
                        "(kubernetes.io/metadata.name) or pods that need access.",
                    )
                )

    for w in wls:
        ingress_policies = [p for p in policies_by_ns.get(w.namespace, []) if "Ingress" in policy_types(p)]
        if not ingress_policies:
            continue
        if not any(policy_selects(p, _labels(w.pod)) for p in ingress_policies):
            findings.append(
                _finding(
                    "np-unselected-pods", "network", "LOW", "Workload isn't covered by any ingress NetworkPolicy",
                    w.kind, w.namespace, w.name,
                    f"{len(ingress_policies)} ingress polic{'y' if len(ingress_policies) == 1 else 'ies'} in "
                    f"{w.namespace}, none selecting this workload's pods",
                    "Add a default-deny ingress policy for the namespace or a policy selecting these pods.",
                )
            )
    return findings


# --- assembly ---------------------------------------------------------------------------


def collect_findings(apis: ClusterApis, include_system: bool) -> Tuple[List[Dict[str, Any]], List[str]]:
    """All static findings (no acceptance applied), plus errors for checks that couldn't run."""
    errors: List[str] = []
    inv = load_inventory(apis, errors)
    wls = workloads(inv, include_system)
    findings: List[Dict[str, Any]] = []
    for name, fn in (
        ("permissions", lambda: _permission_findings(inv, include_system) + _service_account_findings(inv, wls)),
        ("workloads", lambda: _workload_findings(wls)),
        ("exposure", lambda: _exposure_findings(inv, include_system)),
        ("network", lambda: _network_findings(inv, wls, include_system)),
    ):
        try:
            findings.extend(fn())
        except Exception as e:  # one broken check must not hide the rest
            logger.exception("k8s posture: %s checks failed", name)
            errors.append(f"{name} checks failed: {type(e).__name__}")
    # De-duplicate (e.g. the same subject bound twice by identical bindings).
    unique: Dict[str, Dict[str, Any]] = {}
    for f in findings:
        unique.setdefault(f["fingerprint"], f)
    return list(unique.values()), errors


def sort_findings(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        findings,
        key=lambda f: (
            _SEVERITY_RANK.get(f["severity"], len(SEVERITIES)),
            _AREA_RANK.get(f["area"], len(AREAS)),
            f["title"],
            f["resource"].get("namespace") or "",
            f["resource"].get("name") or "",
            f["fingerprint"],
        ),
    )


def summarize(findings: List[Dict[str, Any]]) -> Tuple[Dict[str, int], Dict[str, int]]:
    summary = {"critical": 0, "high": 0, "medium": 0, "low": 0, "accepted": 0}
    areas = {a: 0 for a in AREAS}
    for f in findings:
        if f.get("accepted"):
            summary["accepted"] += 1
            continue
        summary[f["severity"].lower()] = summary.get(f["severity"].lower(), 0) + 1
        areas[f["area"]] = areas.get(f["area"], 0) + 1
    return summary, areas


def acceptances(db: Session) -> Dict[str, str]:
    return {a.fingerprint: a.reason for a in db.query(models.K8sPostureAcceptance).all()}


def apply_acceptances(findings: List[Dict[str, Any]], accepted: Dict[str, str]) -> List[Dict[str, Any]]:
    out = []
    for f in findings:
        copy = dict(f)
        reason = accepted.get(f["fingerprint"])
        copy["accepted"] = reason is not None
        copy["accepted_reason"] = reason
        out.append(copy)
    return out


_cache_lock = threading.Lock()
_cache: Dict[Tuple[str, bool], Tuple[float, List[Dict[str, Any]], List[str]]] = {}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _cached_findings(apis: ClusterApis, include_system: bool, use_cache: bool) -> Tuple[List[Dict[str, Any]], List[str]]:
    key = (apis.key, include_system)
    now = time.monotonic()
    if use_cache:
        with _cache_lock:
            hit = _cache.get(key)
        if hit is not None and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1], hit[2]
    findings, errors = collect_findings(apis, include_system)
    with _cache_lock:
        _cache[key] = (now, findings, errors)
    return findings, errors


def _empty(connected: bool, errors: Optional[List[str]] = None) -> Dict[str, Any]:
    summary, areas = summarize([])
    return {
        "generated_at": datetime.utcnow(),
        "cluster_connected": connected,
        "summary": summary,
        "areas": areas,
        "findings": [],
        "errors": errors or [],
    }


def get_posture(db: Session, include_system: bool = False, use_cache: bool = True) -> Dict[str, Any]:
    """``GET /api/security-audit/posture`` body. Static findings are cached 60 s per
    (cluster, include_system); acceptances and connectivity-test findings are applied
    on every call so accept/un-accept shows up immediately."""
    apis = build_apis(db)
    if apis is None:
        return _empty(False)
    findings, errors = _cached_findings(apis, include_system, use_cache)
    findings = list(findings)
    try:
        from app.services import k8s_netprobe_service  # local import: it imports this module

        findings.extend(
            f for f in k8s_netprobe_service.posture_findings(db)
            if not skip_namespace(f["resource"].get("namespace"), include_system)
        )
    except Exception:
        logger.exception("k8s posture: could not merge connectivity test findings")
    findings = sort_findings(apply_acceptances(findings, acceptances(db)))
    summary, areas = summarize(findings)
    return {
        "generated_at": datetime.utcnow(),
        "cluster_connected": True,
        "summary": summary,
        "areas": areas,
        "findings": findings,
        "errors": errors,
    }


def accept(db: Session, fp: str, reason: str, accepted_by: str) -> None:
    if not FINGERPRINT_RE.match(fp or ""):
        raise ValueError("invalid fingerprint")
    reason = (reason or "").strip()
    if not 1 <= len(reason) <= 300:
        raise ValueError("reason must be 1-300 characters")
    row = db.query(models.K8sPostureAcceptance).filter(models.K8sPostureAcceptance.fingerprint == fp).first()
    if row is None:
        db.add(models.K8sPostureAcceptance(fingerprint=fp, reason=reason, accepted_by=accepted_by))
    else:
        row.reason = reason
        row.accepted_by = accepted_by
        row.created_at = datetime.utcnow()
    db.commit()


def unaccept(db: Session, fp: str) -> None:
    db.query(models.K8sPostureAcceptance).filter(models.K8sPostureAcceptance.fingerprint == fp).delete(
        synchronize_session=False
    )
    db.commit()


def snapshot(db: Session) -> Dict[str, int]:
    """Compute a fresh posture (no cache), persist it, and return how many
    non-accepted fingerprints are new since the previous snapshot. The first
    snapshot is the baseline (0 new). Called by the SBOM full scan."""
    result = get_posture(db, include_system=False, use_cache=False)
    if not result["cluster_connected"]:
        return {"new_findings": 0}
    findings = result["findings"]
    current = {f["fingerprint"] for f in findings if not f.get("accepted")}
    previous = (
        db.query(models.K8sPostureSnapshot).order_by(models.K8sPostureSnapshot.id.desc()).first()
    )
    new = 0
    if previous is not None:
        try:
            before = {f.get("fingerprint") for f in json.loads(previous.findings_json or "[]") if isinstance(f, dict)}
        except ValueError:
            before = set()
        new = len(current - before)
    db.add(
        models.K8sPostureSnapshot(
            findings_json=json.dumps(findings, default=str),
            summary_json=json.dumps({"summary": result["summary"], "areas": result["areas"], "new_findings": new}),
        )
    )
    db.commit()
    keep = [
        row.id
        for row in db.query(models.K8sPostureSnapshot.id)
        .order_by(models.K8sPostureSnapshot.id.desc())
        .limit(SNAPSHOTS_KEPT)
    ]
    if keep:
        db.query(models.K8sPostureSnapshot).filter(models.K8sPostureSnapshot.id.notin_(keep)).delete(
            synchronize_session=False
        )
        db.commit()
    return {"new_findings": new}
