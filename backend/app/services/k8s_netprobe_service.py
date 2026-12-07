"""Security Center connectivity test: does the CNI really enforce NetworkPolicies?

Manual, admin-only, and the only part of the Security Center that *creates*
cluster resources. Safety rules (all enforced in code here):

* Only namespaces named ``weaverai-netprobe-(src|dst)-<6 lowercase alnum>`` and
  labelled ``app.kubernetes.io/managed-by=weaverai-netprobe`` are created, and only
  namespaces matching BOTH the label and the name pattern are ever deleted (the
  run's own in ``finally``, plus a sweep of leftovers older than 30 min at startup
  and before each run).
* Pods are hardened (non-root 65534, read-only rootfs, drop ALL, no SA token,
  small limits, activeDeadlineSeconds 300). The probe script is a fixed constant
  that reads ``host port`` lines from a mounted ConfigMap; nothing user- or
  cluster-derived is interpolated into a shell string, and every target is
  validated (``<svc>.<ns>.svc`` DNS labels, port 1-65535) before it is written.
* Single-flight: an in-process lock plus an atomic conditional UPDATE on the
  ``k8s_netprobe_state`` row (same idea as ``sbom_scheduler.claim_run``), so no two
  workers run a test at once.

Steps: (1) canary -- an httpd pod + Service in dst; a probe pod in src must reach it
(baseline), then after a default-deny ingress policy in dst it must not;
(2) real Services -- the same baseline probe pod also TCP-connects to up to
``k8s_netprobe_max_targets`` ClusterIP Service ports in other namespaces and each
result is compared with a simplified NetworkPolicy evaluation
(``k8s_posture_service.ingress_allowed``).
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import string
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.database import SessionLocal
from app.services import k8s_posture_service as posture
from app.services.cluster_service import get_current_cluster_info
from app.services.security_audit_service import _create_api_client

logger = logging.getLogger(__name__)

MANAGED_BY_LABEL = "app.kubernetes.io/managed-by"
MANAGED_BY_VALUE = "weaverai-netprobe"
NAMESPACE_RE = re.compile(r"^weaverai-netprobe-(src|dst)-[a-z0-9]{6}$")
_DNS_LABEL = r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?"
TARGET_HOST_RE = re.compile(rf"^{_DNS_LABEL}\.{_DNS_LABEL}\.svc$")
_LOG_LINE_RE = re.compile(r"^(OK|FAIL) (\S+) (\d+)$")

SWEEP_MIN_AGE = timedelta(minutes=30)
RUNS_KEPT = 10
STATE_ID = 1
POD_DEADLINE_SECONDS = 300
SETTLE_SECONDS = 5.0
POLL_SECONDS = 2.0
READY_TIMEOUT_SECONDS = 120.0
_REQUEST_TIMEOUT = 30

CANARY_NAME = "weaverai-netprobe-canary"
CANARY_PORT = 8080
DENY_POLICY_NAME = "weaverai-netprobe-deny-ingress"
PROBE_APP_LABEL = "weaverai-netprobe"

# Fixed script: targets are only ever read as data from the mounted ConfigMap.
PROBE_SCRIPT = """\
while read -r host port rest; do
  [ -n "$host" ] || continue
  if nc -z -w 3 "$host" "$port" </dev/null >/dev/null 2>&1; then
    echo "OK $host $port"
  else
    echo "FAIL $host $port"
  fi
done < /probe/targets
echo DONE
"""

_PULL_ERRORS = {"ErrImagePull", "ImagePullBackOff", "InvalidImageName", "CreateContainerConfigError",
                "CreateContainerError"}

_inproc_lock = threading.Lock()


class NetprobeError(RuntimeError):
    """A step failed in a way that has a readable explanation."""


class NetprobeAlreadyRunning(RuntimeError):
    pass


class ClusterNotConnected(RuntimeError):
    pass


# --- resource bodies ------------------------------------------------------------------


def _base_labels() -> Dict[str, str]:
    return {MANAGED_BY_LABEL: MANAGED_BY_VALUE}


def namespace_body(name: str) -> Dict[str, Any]:
    if not NAMESPACE_RE.match(name):
        raise ValueError(f"refusing to create namespace {name!r}")
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": name,
            "labels": {**_base_labels(), "pod-security.kubernetes.io/enforce": "restricted"},
        },
    }


def _container_security_context() -> Dict[str, Any]:
    return {
        "runAsNonRoot": True,
        "runAsUser": 65534,
        "runAsGroup": 65534,
        "readOnlyRootFilesystem": True,
        "allowPrivilegeEscalation": False,
        "privileged": False,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def _pod_body(name: str, labels: Dict[str, str], container: Dict[str, Any], volumes: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "labels": {**_base_labels(), **labels}},
        "spec": {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "activeDeadlineSeconds": POD_DEADLINE_SECONDS,
            "terminationGracePeriodSeconds": 1,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 65534,
                "runAsGroup": 65534,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    **container,
                    "imagePullPolicy": "IfNotPresent",
                    "securityContext": _container_security_context(),
                    "resources": {
                        "requests": {"cpu": "50m", "memory": "16Mi"},
                        "limits": {"cpu": "100m", "memory": "32Mi"},
                    },
                }
            ],
            "volumes": volumes,
        },
    }


def canary_pod_body(image: str) -> Dict[str, Any]:
    return _pod_body(
        CANARY_NAME,
        {"app.kubernetes.io/name": CANARY_NAME},
        {
            "name": "httpd",
            "image": image,
            "command": ["httpd", "-f", "-p", str(CANARY_PORT), "-h", "/www"],
            "ports": [{"containerPort": CANARY_PORT, "protocol": "TCP"}],
            "readinessProbe": {"tcpSocket": {"port": CANARY_PORT}, "periodSeconds": 1, "failureThreshold": 3},
            "volumeMounts": [{"name": "www", "mountPath": "/www", "readOnly": True}],
        },
        [{"name": "www", "emptyDir": {"sizeLimit": "1Mi"}}],
    )


def canary_service_body() -> Dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": CANARY_NAME, "labels": _base_labels()},
        "spec": {
            "type": "ClusterIP",
            "selector": {"app.kubernetes.io/name": CANARY_NAME},
            "ports": [{"port": CANARY_PORT, "targetPort": CANARY_PORT, "protocol": "TCP"}],
        },
    }


def deny_policy_body() -> Dict[str, Any]:
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": DENY_POLICY_NAME, "labels": _base_labels()},
        "spec": {"podSelector": {}, "policyTypes": ["Ingress"]},
    }


def probe_pod_labels() -> Dict[str, str]:
    return {**_base_labels(), "app.kubernetes.io/name": PROBE_APP_LABEL}


def probe_pod_body(name: str, image: str, config_map: str) -> Dict[str, Any]:
    return _pod_body(
        name,
        {"app.kubernetes.io/name": PROBE_APP_LABEL},
        {
            "name": "probe",
            "image": image,
            "command": ["sh", "-c", PROBE_SCRIPT],
            "volumeMounts": [{"name": "targets", "mountPath": "/probe", "readOnly": True}],
        },
        [{"name": "targets", "configMap": {"name": config_map}}],
    )


def validate_target(host: str, port: Any) -> Tuple[str, int]:
    if not isinstance(host, str) or not TARGET_HOST_RE.match(host):
        raise NetprobeError(f"Refusing to probe invalid host {host!r}")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise NetprobeError(f"Refusing to probe invalid port {port!r}")
    return host, port


def targets_config_map_body(name: str, targets: List[Tuple[str, int]]) -> Dict[str, Any]:
    lines = [f"{h} {p}" for h, p in (validate_target(h, p) for h, p in targets)]
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": name, "labels": _base_labels()},
        "data": {"targets": "\n".join(lines) + "\n"},
    }


def parse_probe_log(text: str) -> Tuple[Dict[Tuple[str, int], bool], bool]:
    """``{(host, port): reachable}`` and whether the script reached its DONE line."""
    results: Dict[Tuple[str, int], bool] = {}
    done = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line == "DONE":
            done = True
            continue
        m = _LOG_LINE_RE.match(line)
        if m:
            results[(m.group(2), int(m.group(3)))] = m.group(1) == "OK"
    return results, done


# --- namespace cleanup ----------------------------------------------------------------


def _is_ours(ns_obj: Any) -> bool:
    md = getattr(ns_obj, "metadata", None)
    name = str(getattr(md, "name", None) or "")
    labels = getattr(md, "labels", None) or {}
    return bool(NAMESPACE_RE.match(name)) and labels.get(MANAGED_BY_LABEL) == MANAGED_BY_VALUE


def _delete_namespace(core: Any, ns_obj: Any) -> bool:
    if not _is_ours(ns_obj):  # never delete anything without the label AND the name pattern
        return False
    name = ns_obj.metadata.name
    try:
        core.delete_namespace(name, propagation_policy="Background", _request_timeout=_REQUEST_TIMEOUT)
        return True
    except ApiException as e:
        if e.status == 404:
            return False
        logger.warning("netprobe: could not delete namespace %s: %s %s", name, e.status, e.reason)
    except Exception as e:
        logger.warning("netprobe: could not delete namespace %s: %s", name, type(e).__name__)
    return False


def delete_owned_namespace(core: Any, name: str) -> bool:
    """Delete one of this run's namespaces after re-reading it and checking it is ours."""
    if not NAMESPACE_RE.match(name):
        return False
    try:
        ns_obj = core.read_namespace(name, _request_timeout=_REQUEST_TIMEOUT)
    except ApiException as e:
        if e.status != 404:
            logger.warning("netprobe: could not read namespace %s for cleanup: %s", name, e.status)
        return False
    except Exception as e:
        logger.warning("netprobe: could not read namespace %s for cleanup: %s", name, type(e).__name__)
        return False
    return _delete_namespace(core, ns_obj)


def _sweep_min_age() -> timedelta:
    return max(SWEEP_MIN_AGE, timedelta(seconds=settings.k8s_netprobe_timeout_sec + 300))


def sweep(core: Any, now: Optional[datetime] = None) -> List[str]:
    """Delete leftover probe namespaces older than 30 min. Only namespaces with the
    managed-by label AND the name pattern are touched."""
    now = now or datetime.now(timezone.utc)
    min_age = _sweep_min_age()
    deleted: List[str] = []
    items = core.list_namespace(
        label_selector=f"{MANAGED_BY_LABEL}={MANAGED_BY_VALUE}", _request_timeout=_REQUEST_TIMEOUT
    ).items or []
    for ns_obj in items:
        if not _is_ours(ns_obj):
            continue
        created = getattr(ns_obj.metadata, "creation_timestamp", None)
        if not isinstance(created, datetime):
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if now - created < min_age:
            continue
        if getattr(getattr(ns_obj, "status", None), "phase", None) == "Terminating":
            continue
        if _delete_namespace(core, ns_obj):
            deleted.append(ns_obj.metadata.name)
    if deleted:
        logger.info("netprobe: swept %d leftover namespace(s): %s", len(deleted), ", ".join(deleted))
    return deleted


# --- orchestration --------------------------------------------------------------------


@dataclass
class Target:
    namespace: str
    service: str
    port: int
    expected: str  # blocked | allowed

    @property
    def host(self) -> str:
        return f"{self.service}.{self.namespace}.svc"


def _random_suffix() -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _port_candidates(pod: Any, target_port: Any) -> Set[Any]:
    candidates: Set[Any] = set()
    container_ports = [
        cp for c in (getattr(getattr(pod, "spec", None), "containers", None) or [])
        for cp in (getattr(c, "ports", None) or [])
    ]
    if isinstance(target_port, str) and not target_port.isdigit():
        candidates.add(target_port)
        for cp in container_ports:
            if getattr(cp, "name", None) == target_port and getattr(cp, "container_port", None):
                candidates.add(int(cp.container_port))
    else:
        number = int(target_port)
        candidates.add(number)
        for cp in container_ports:
            if getattr(cp, "container_port", None) == number and getattr(cp, "name", None):
                candidates.add(str(cp.name))
    return candidates


def discover_targets(
    services: List[Any], pods: List[Any], policies: List[Any], src_namespace: str,
    include_system: bool, max_targets: int,
) -> List[Target]:
    src_ns_labels = {
        "kubernetes.io/metadata.name": src_namespace,
        **namespace_body(src_namespace)["metadata"]["labels"],
    }
    src_pod_labels = probe_pod_labels()
    policies_by_ns: Dict[str, List[Any]] = {}
    for p in policies:
        policies_by_ns.setdefault(getattr(p.metadata, "namespace", "") or "", []).append(p)
    pods_by_ns: Dict[str, List[Any]] = {}
    for pod in pods:
        if getattr(getattr(pod, "status", None), "phase", None) != "Running":
            continue
        pods_by_ns.setdefault(getattr(pod.metadata, "namespace", "") or "", []).append(pod)

    targets: List[Target] = []
    for svc in sorted(services, key=lambda s: (s.metadata.namespace or "", s.metadata.name or "")):
        ns, name = svc.metadata.namespace or "", svc.metadata.name or ""
        if posture.skip_namespace(ns, include_system):
            continue
        spec = svc.spec
        if (getattr(spec, "type", None) or "ClusterIP") != "ClusterIP":
            continue
        cluster_ip = getattr(spec, "cluster_ip", None)
        if not cluster_ip or cluster_ip == "None":
            continue
        selector = getattr(spec, "selector", None) or {}
        if not selector:
            continue
        if not (TARGET_HOST_RE.match(f"{name}.{ns}.svc")):
            continue
        backing = [p for p in pods_by_ns.get(ns, [])
                   if all((p.metadata.labels or {}).get(k) == v for k, v in selector.items())]
        if not backing:
            continue
        for sp in sorted(getattr(spec, "ports", None) or [], key=lambda p: p.port):
            if (getattr(sp, "protocol", None) or "TCP") != "TCP":
                continue
            port = getattr(sp, "port", None)
            if not isinstance(port, int) or not 1 <= port <= 65535:
                continue
            target_port = getattr(sp, "target_port", None) or port
            allowed = any(
                posture.ingress_allowed(
                    policies_by_ns.get(ns, []), dict(p.metadata.labels or {}),
                    _port_candidates(p, target_port), src_ns_labels, src_pod_labels,
                )
                for p in backing
            )
            targets.append(Target(ns, name, port, "allowed" if allowed else "blocked"))
            if len(targets) >= max_targets:
                return targets
    return targets


def classify(target: Target, reachable: bool) -> Dict[str, Any]:
    if reachable and target.expected == "blocked":
        verdict, severity = "leak", "CRITICAL"
    elif reachable:
        verdict, severity = "ok", "MEDIUM"
    elif target.expected == "allowed":
        verdict, severity = "blocked_unexpectedly", None
    else:
        verdict, severity = "ok", None
    return {
        "target": f"{target.service}/{target.namespace}:{target.port}",
        "namespace": target.namespace,
        "service": target.service,
        "port": target.port,
        "reachable": reachable,
        "expected": target.expected,
        "verdict": verdict,
        "finding_severity": severity,
    }


_VERDICT_ORDER = {"leak": 0, "blocked_unexpectedly": 1, "ok": 2}


class Runner:
    """One connectivity test against the given CoreV1Api/NetworkingV1Api-like objects."""

    def __init__(
        self,
        core: Any,
        networking: Any,
        *,
        image: str,
        timeout_sec: float,
        max_targets: int,
        include_system: bool = False,
        heartbeat: Callable[[], None] = lambda: None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        suffix: Optional[str] = None,
    ) -> None:
        self.core = core
        self.networking = networking
        self.image = image
        self.timeout_sec = timeout_sec
        self.max_targets = max_targets
        self.include_system = include_system
        self.heartbeat = heartbeat
        self.sleep = sleep
        self.clock = clock
        self.suffix = suffix or _random_suffix()
        self.src = f"weaverai-netprobe-src-{self.suffix}"
        self.dst = f"weaverai-netprobe-dst-{self.suffix}"
        self.created: List[str] = []
        self._deadline = 0.0

    # -- helpers --
    def _remaining(self) -> float:
        return self._deadline - self.clock()

    def _check_time(self, step: str) -> None:
        if self._remaining() <= 0:
            raise NetprobeError(f"Timed out after {int(self.timeout_sec)} s while {step}")

    def _pod_problem(self, pod: Any) -> Optional[str]:
        for cs in getattr(getattr(pod, "status", None), "container_statuses", None) or []:
            reason = getattr(getattr(getattr(cs, "state", None), "waiting", None), "reason", None)
            if reason in _PULL_ERRORS:
                return (f"The test pod can't start ({reason}); check that K8S_NETPROBE_IMAGE "
                        f"({self.image}) can be pulled by the cluster")
        return None

    def _wait_ready(self, namespace: str, name: str) -> None:
        limit = min(READY_TIMEOUT_SECONDS, max(self._remaining(), 0))
        end = self.clock() + limit
        while True:
            pod = self.core.read_namespaced_pod(name, namespace, _request_timeout=_REQUEST_TIMEOUT)
            problem = self._pod_problem(pod)
            if problem:
                raise NetprobeError(problem)
            status = getattr(pod, "status", None)
            phase = getattr(status, "phase", None)
            if phase in ("Failed", "Succeeded"):
                raise NetprobeError(f"The canary pod stopped unexpectedly (phase {phase})")
            if any(getattr(c, "type", None) == "Ready" and getattr(c, "status", None) == "True"
                   for c in (getattr(status, "conditions", None) or [])):
                return
            if self.clock() >= end:
                raise NetprobeError(f"The canary pod was not ready after {int(limit)} s")
            self.heartbeat()
            self.sleep(POLL_SECONDS)

    def _probe(self, name: str, targets: List[Tuple[str, int]]) -> Dict[Tuple[str, int], bool]:
        cm_name = f"{name}-targets"
        self.core.create_namespaced_config_map(
            self.src, targets_config_map_body(cm_name, targets), _request_timeout=_REQUEST_TIMEOUT
        )
        self.core.create_namespaced_pod(
            self.src, probe_pod_body(name, self.image, cm_name), _request_timeout=_REQUEST_TIMEOUT
        )
        # Each target can take up to ~3 s (nc -w 3) plus DNS; never past the run deadline.
        limit = max(min(self._remaining(), 30 + 5 * len(targets)), 0)
        end = self.clock() + limit
        while True:
            pod = self.core.read_namespaced_pod(name, self.src, _request_timeout=_REQUEST_TIMEOUT)
            problem = self._pod_problem(pod)
            if problem:
                raise NetprobeError(problem)
            phase = getattr(getattr(pod, "status", None), "phase", None)
            if phase in ("Succeeded", "Failed"):
                break
            if self.clock() >= end:
                raise NetprobeError(f"The probe pod did not finish within {int(limit)} s")
            self.heartbeat()
            self.sleep(POLL_SECONDS)
        try:
            log = self.core.read_namespaced_pod_log(
                name, self.src, container="probe", _request_timeout=_REQUEST_TIMEOUT
            )
        except ApiException as e:
            raise NetprobeError(f"Could not read the probe pod log ({e.status} {e.reason})")
        results, done = parse_probe_log(log if isinstance(log, str) else str(log))
        if not done:
            raise NetprobeError("The probe pod exited before checking every target")
        return results

    # -- the run --
    def run(self) -> Dict[str, Any]:
        self._deadline = self.clock() + self.timeout_sec
        try:
            try:
                sweep(self.core)
            except Exception as e:
                logger.warning("netprobe: pre-run sweep failed: %s", type(e).__name__)
            for ns in (self.src, self.dst):
                self.core.create_namespace(namespace_body(ns), _request_timeout=_REQUEST_TIMEOUT)
                self.created.append(ns)
            self.heartbeat()

            targets = discover_targets(
                list(self.core.list_service_for_all_namespaces(_request_timeout=_REQUEST_TIMEOUT).items or []),
                list(self.core.list_pod_for_all_namespaces(_request_timeout=_REQUEST_TIMEOUT).items or []),
                list(self.networking.list_network_policy_for_all_namespaces(
                    _request_timeout=_REQUEST_TIMEOUT).items or []),
                self.src, self.include_system, self.max_targets,
            )

            self.core.create_namespaced_pod(self.dst, canary_pod_body(self.image), _request_timeout=_REQUEST_TIMEOUT)
            self.core.create_namespaced_service(self.dst, canary_service_body(), _request_timeout=_REQUEST_TIMEOUT)
            self._wait_ready(self.dst, CANARY_NAME)
            self._check_time("starting the canary")

            canary = (f"{CANARY_NAME}.{self.dst}.svc", CANARY_PORT)
            baseline = self._probe("probe-baseline", [canary] + [(t.host, t.port) for t in targets])
            results = sorted(
                (classify(t, baseline.get((t.host, t.port), False)) for t in targets),
                key=lambda r: (_VERDICT_ORDER[r["verdict"]], r["namespace"], r["service"], r["port"]),
            )

            if not baseline.get(canary, False):
                enforcement = {
                    "verdict": "inconclusive",
                    "detail": "The test pod couldn't reach the canary even before any NetworkPolicy was "
                              "applied, so the network path or cluster DNS may be broken (or egress from "
                              "new namespaces is blocked cluster-wide).",
                }
            else:
                try:
                    self._check_time("checking enforcement")
                    self.networking.create_namespaced_network_policy(
                        self.dst, deny_policy_body(), _request_timeout=_REQUEST_TIMEOUT
                    )
                    self.sleep(SETTLE_SECONDS)
                    after = self._probe("probe-deny", [canary])
                    if after.get(canary, False):
                        enforcement = {
                            "verdict": "not_enforced",
                            "detail": "The canary was still reachable after a default-deny ingress "
                                      "NetworkPolicy was applied: the CNI does not enforce NetworkPolicies.",
                        }
                    else:
                        enforcement = {
                            "verdict": "enforced",
                            "detail": "The canary was reachable before and blocked after a default-deny "
                                      "ingress NetworkPolicy, so the CNI enforces NetworkPolicies.",
                        }
                except (NetprobeError, ApiException) as e:
                    enforcement = {"verdict": "inconclusive", "detail": readable_error(e)}
            return {"enforcement": enforcement, "results": results}
        finally:
            for ns in reversed(self.created):
                delete_owned_namespace(self.core, ns)


def readable_error(e: BaseException) -> str:
    if isinstance(e, NetprobeError):
        return str(e)
    if isinstance(e, ApiException):
        message = ""
        try:
            body = json.loads(e.body) if e.body else {}
            message = str(body.get("message") or "")[:300]
        except (TypeError, ValueError, AttributeError):
            message = ""
        if e.status == 403:
            return f"The platform's cluster credentials aren't allowed to do this ({message or e.reason})"
        return f"Kubernetes API error {e.status} {e.reason}" + (f": {message}" if message else "")
    return f"Unexpected error: {type(e).__name__}"


# --- single-flight + persistence -------------------------------------------------------


def _stale_after() -> timedelta:
    return timedelta(seconds=settings.k8s_netprobe_timeout_sec + 120)


def _get_state(db: Session) -> models.K8sNetprobeState:
    state = db.get(models.K8sNetprobeState, STATE_ID)
    if state is not None:
        return state
    db.add(models.K8sNetprobeState(id=STATE_ID, status="idle"))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    state = db.get(models.K8sNetprobeState, STATE_ID)
    assert state is not None
    return state


def claim(db: Session) -> bool:
    """Atomically flip the state row to running; True only for the caller that won."""
    _get_state(db)
    now = datetime.utcnow()
    result = db.execute(
        update(models.K8sNetprobeState)
        .where(
            models.K8sNetprobeState.id == STATE_ID,
            or_(
                models.K8sNetprobeState.status != "running",
                models.K8sNetprobeState.heartbeat_at.is_(None),
                models.K8sNetprobeState.heartbeat_at < now - _stale_after(),
            ),
        )
        .values(status="running", heartbeat_at=now, run_id=None)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return bool(getattr(result, "rowcount", 0) == 1)


def _release(db: Session) -> None:
    db.execute(
        update(models.K8sNetprobeState)
        .where(models.K8sNetprobeState.id == STATE_ID)
        .values(status="idle", heartbeat_at=datetime.utcnow())
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _heartbeat(db: Session) -> None:
    db.execute(
        update(models.K8sNetprobeState)
        .where(models.K8sNetprobeState.id == STATE_ID)
        .values(heartbeat_at=datetime.utcnow())
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _prune_runs(db: Session) -> None:
    keep = [r.id for r in db.query(models.K8sNetprobeRun.id).order_by(models.K8sNetprobeRun.id.desc()).limit(RUNS_KEPT)]
    if keep:
        db.query(models.K8sNetprobeRun).filter(models.K8sNetprobeRun.id.notin_(keep)).delete(
            synchronize_session=False
        )
        db.commit()


def _build_apis(db: Session) -> Optional[Tuple[Any, Any]]:
    info = get_current_cluster_info(db)
    if not info:
        return None
    api_client = _create_api_client(info)
    return client.CoreV1Api(api_client), client.NetworkingV1Api(api_client)


def _finish(db: Session, run_id: int, status: str, outcome: Optional[Dict[str, Any]], error: Optional[str]) -> None:
    run = db.get(models.K8sNetprobeRun, run_id)
    if run is None:
        return
    run.status = status
    run.finished_at = datetime.utcnow()
    run.error = error
    if outcome is not None:
        run.enforcement_json = json.dumps(outcome.get("enforcement"))
        run.results_json = json.dumps(outcome.get("results") or [])
    db.commit()


def execute(db: Session, run_id: int, core: Any, networking: Any, include_system: bool, **runner_kwargs: Any) -> None:
    """Run a claimed test and record the outcome; never raises."""
    try:
        runner = Runner(
            core, networking,
            image=settings.k8s_netprobe_image,
            timeout_sec=settings.k8s_netprobe_timeout_sec,
            max_targets=settings.k8s_netprobe_max_targets,
            include_system=include_system,
            heartbeat=lambda: _heartbeat(db),
            **runner_kwargs,
        )
        outcome = runner.run()
        _finish(db, run_id, "completed", outcome, None)
    except Exception as e:
        logger.warning("netprobe run %s failed: %s", run_id, type(e).__name__, exc_info=not isinstance(
            e, (NetprobeError, ApiException)))
        db.rollback()
        _finish(db, run_id, "failed", None, readable_error(e))


def _thread_main(run_id: int, include_system: bool) -> None:
    db = SessionLocal()
    try:
        apis = _build_apis(db)
        if apis is None:
            _finish(db, run_id, "failed", None, "No cluster connected")
        else:
            execute(db, run_id, apis[0], apis[1], include_system)
    except Exception:
        logger.exception("netprobe run %s crashed", run_id)
        try:
            db.rollback()
            _finish(db, run_id, "failed", None, "Unexpected error")
        except Exception:
            pass
    finally:
        try:
            db.rollback()
            _release(db)
        except Exception:
            logger.exception("netprobe: could not release the run lock")
        db.close()
        _inproc_lock.release()


def start_run(db: Session, include_system: bool = False, started_by: str = "") -> int:
    """Claim and start a connectivity test on a background thread."""
    if get_current_cluster_info(db) is None:
        raise ClusterNotConnected("Connect a cluster first")
    if not _inproc_lock.acquire(blocking=False):
        raise NetprobeAlreadyRunning("A connectivity test is already running")
    try:
        if not claim(db):
            raise NetprobeAlreadyRunning("A connectivity test is already running")
        try:
            run = models.K8sNetprobeRun(status="running", include_system=include_system, started_by=started_by)
            db.add(run)
            db.commit()
            run_id = run.id
            db.execute(
                update(models.K8sNetprobeState)
                .where(models.K8sNetprobeState.id == STATE_ID)
                .values(run_id=run_id)
                .execution_options(synchronize_session=False)
            )
            db.commit()
            _prune_runs(db)
            threading.Thread(
                target=_thread_main, args=(run_id, include_system), daemon=True, name="k8s-netprobe"
            ).start()
        except Exception:
            db.rollback()
            _release(db)
            raise
    except Exception:
        _inproc_lock.release()
        raise
    return run_id


def _run_dict(run: models.K8sNetprobeRun) -> Dict[str, Any]:
    try:
        enforcement = json.loads(run.enforcement_json) if run.enforcement_json else None
    except ValueError:
        enforcement = None
    try:
        results = json.loads(run.results_json or "[]")
    except ValueError:
        results = []
    return {
        "id": run.id,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "error": run.error,
        "enforcement": enforcement,
        "results": results,
    }


def latest_run(db: Session) -> Optional[Dict[str, Any]]:
    run = db.query(models.K8sNetprobeRun).order_by(models.K8sNetprobeRun.id.desc()).first()
    if run is None:
        return None
    if run.status == "running":
        state = db.get(models.K8sNetprobeState, STATE_ID)
        alive = (
            state is not None
            and state.status == "running"
            and state.run_id == run.id
            and state.heartbeat_at is not None
            and state.heartbeat_at >= datetime.utcnow() - _stale_after()
        )
        if not alive:  # its worker died (e.g. backend restart)
            run.status = "failed"
            run.finished_at = datetime.utcnow()
            run.error = "Interrupted before it finished (backend restarted?)"
            db.commit()
    return _run_dict(run)


def posture_findings(db: Session) -> List[Dict[str, Any]]:
    """Posture findings from the latest *completed* run (merged into GET /posture)."""
    run = (
        db.query(models.K8sNetprobeRun)
        .filter(models.K8sNetprobeRun.status == "completed")
        .order_by(models.K8sNetprobeRun.id.desc())
        .first()
    )
    if run is None:
        return []
    data = _run_dict(run)
    findings: List[Dict[str, Any]] = []
    enforcement = data["enforcement"] or {}
    if enforcement.get("verdict") == "not_enforced":
        findings.append(
            posture._finding(
                "cni-not-enforcing", "network", "CRITICAL",
                "Your CNI is not enforcing NetworkPolicies, so every policy in the cluster is decorative",
                "Cluster", None, "network",
                f"Connectivity test #{run.id}: a default-deny ingress policy did not block the canary",
                "Install or enable a CNI that enforces NetworkPolicies (e.g. Calico or Cilium), then re-run "
                "the connectivity test.",
            )
        )
    for r in data["results"]:
        if not isinstance(r, dict):
            continue
        if r.get("verdict") == "leak":
            findings.append(
                posture._finding(
                    "np-leak", "network", "CRITICAL", "NetworkPolicy should block this Service, but it is reachable",
                    "Service", r.get("namespace"), str(r.get("service") or ""),
                    f"Port {r.get('port')} was reachable from a temporary namespace in connectivity test #{run.id}, "
                    "although the namespace's policies should block it",
                    "Check that the CNI enforces NetworkPolicies and that the policy selects these pods and ports.",
                    detail_key=str(r.get("port")),
                )
            )
        elif r.get("verdict") == "ok" and r.get("reachable"):
            findings.append(
                posture._finding(
                    "np-cross-namespace", "network", "MEDIUM", "Reachable from any namespace",
                    "Service", r.get("namespace"), str(r.get("service") or ""),
                    f"Port {r.get('port')} accepted a connection from a temporary namespace with no special "
                    f"labels (connectivity test #{run.id})",
                    "Add an ingress NetworkPolicy that only admits the namespaces and pods that call this Service.",
                    detail_key=str(r.get("port")),
                )
            )
    return findings


def startup_sweep() -> None:
    """Best-effort cleanup of leftover probe namespaces (called at backend startup)."""
    db = SessionLocal()
    try:
        apis = _build_apis(db)
        if apis is not None:
            sweep(apis[0])
    except Exception as e:
        logger.info("netprobe: startup sweep skipped: %s", type(e).__name__)
    finally:
        db.close()
