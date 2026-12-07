"""Plain-language diagnosis of why a pod is not ready.

``kubectl describe pod`` in structured form: container states, pod conditions and
recent events, plus a one-line headline and a hint on what to do about it.
"""

from typing import Any, Dict, List, Optional, Tuple

from kubernetes.client.rest import ApiException

MAX_EVENTS = 15

# Container waiting reason -> (headline, hint)
_WAITING: Dict[str, Tuple[str, str]] = {
    "ImagePullBackOff": ("Can't pull the image", "Check that the image and tag exist and that the registry credentials (pull secret) are valid."),
    "ErrImagePull": ("Can't pull the image", "Check that the image and tag exist and that the registry credentials (pull secret) are valid."),
    "InvalidImageName": ("Can't pull the image", "The image name is not valid. Check the image reference."),
    "ErrImageNeverPull": ("Can't pull the image", "The image is not present on the node and pulling is disabled."),
    "CrashLoopBackOff": ("The container keeps crashing", "Open the pod's Logs: they show the output of the previous run."),
    "CreateContainerConfigError": ("The container can't be created", "A Secret or ConfigMap it uses is probably missing, or its configuration is invalid."),
    "CreateContainerError": ("The container can't be created", "A Secret or ConfigMap it uses is probably missing, or its configuration is invalid."),
    "RunContainerError": ("The container can't start", "Check the command and arguments, and the pod's events."),
    "ContainerCreating": ("Still starting", "The container is being created. If this lasts, check the events below (often storage or image pulls)."),
    "PodInitializing": ("Still starting", "Init containers are still running."),
}

# Scheduler message keyword -> hint, first match wins.
_SCHEDULING_HINTS: List[Tuple[str, str]] = [
    ("insufficient memory", "No node has enough free memory. Free up memory, lower the pod's memory request, or add a node."),
    ("insufficient cpu", "No node has enough free CPU. Free up CPU, lower the pod's CPU request, or add a node."),
    ("insufficient nvidia.com/gpu", "No node has a free GPU."),
    ("untolerated taint", "The nodes are tainted and the pod doesn't tolerate the taint."),
    ("had taint", "The nodes are tainted and the pod doesn't tolerate the taint."),
    ("node affinity", "No node matches the pod's node selector or affinity."),
    ("node selector", "No node matches the pod's node selector or affinity."),
    ("volume node affinity", "The storage volume lives on a node that can't run this pod."),
    ("persistentvolumeclaim", "Waiting for storage: a PersistentVolumeClaim isn't bound or doesn't exist."),
    ("unbound", "Waiting for storage: a PersistentVolumeClaim isn't bound."),
]


def _s(value: Any) -> Optional[str]:
    return None if value is None else str(value)


def _container(cs: Any, init: bool) -> Dict[str, Any]:
    state = getattr(cs, "state", None)
    waiting = getattr(state, "waiting", None)
    terminated = getattr(state, "terminated", None)
    running = getattr(state, "running", None)
    if waiting is not None:
        kind, reason, message, exit_code = "waiting", waiting.reason, waiting.message, None
    elif terminated is not None:
        kind, reason, message, exit_code = "terminated", terminated.reason, terminated.message, terminated.exit_code
    elif running is not None:
        kind, reason, message, exit_code = "running", None, None, None
    else:
        kind, reason, message, exit_code = "unknown", None, None, None
    return {
        "name": cs.name,
        "init": init,
        "state": kind,
        "reason": _s(reason),
        "message": _s(message),
        "exit_code": exit_code,
        "ready": bool(getattr(cs, "ready", False)),
        "restart_count": int(getattr(cs, "restart_count", 0) or 0),
        "image": _s(getattr(cs, "image", None)),
    }


def _event_time(ev: Any) -> Optional[Any]:
    return (
        getattr(ev, "last_timestamp", None)
        or getattr(ev, "event_time", None)
        or getattr(getattr(ev, "metadata", None), "creation_timestamp", None)
    )


def _events(events: List[Any]) -> List[Dict[str, Any]]:
    def key(ev: Any) -> float:
        t = _event_time(ev)
        return t.timestamp() if t is not None else 0.0

    out = []
    for ev in sorted(events, key=key, reverse=True)[:MAX_EVENTS]:
        t = _event_time(ev)
        out.append(
            {
                "type": _s(getattr(ev, "type", None)) or "Normal",
                "reason": _s(getattr(ev, "reason", None)) or "",
                "message": _s(getattr(ev, "message", None)) or "",
                "count": max(int(getattr(ev, "count", None) or 1), 1),
                "last_seen": t.isoformat() if t is not None else None,
            }
        )
    return out


def _scheduling_hint(message: str) -> str:
    low = message.lower()
    for needle, hint in _SCHEDULING_HINTS:
        if needle in low:
            return hint
    return "The scheduler can't place the pod on any node. The message above says why."


def _diagnose(containers: List[Dict[str, Any]], conditions: List[Dict[str, Any]], events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """headline / hint / detail / reason for the most relevant problem."""
    for c in containers:  # init containers first
        if c["state"] == "waiting" and c["reason"] in _WAITING:
            headline, hint = _WAITING[c["reason"]]
            if c["reason"] in ("ContainerCreating", "PodInitializing"):
                continue  # only a hint of last resort, see below
            return {"headline": headline, "hint": hint, "detail": c["message"] or c["image"] or "", "reason": c["reason"]}
    for c in containers:
        if c["state"] == "terminated" and c["reason"] == "OOMKilled":
            return {"headline": "The container ran out of memory", "hint": "Raise the memory limit, or reduce the app's memory use.", "detail": f"{c['name']} was killed (exit code {c['exit_code']}).", "reason": "OOMKilled"}
    for c in containers:
        if c["state"] == "terminated" and c["exit_code"] not in (0, None):
            return {"headline": "The container exited with an error", "hint": "Open the pod's Logs to see why.", "detail": f"{c['name']} exited with code {c['exit_code']}" + (f": {c['reason']}" if c["reason"] else ""), "reason": c["reason"]}
    for cond in conditions:
        if cond["type"] == "PodScheduled" and cond["status"] == "False":
            msg = cond["message"] or ""
            return {"headline": "No node can run this pod yet", "hint": _scheduling_hint(msg), "detail": msg, "reason": cond["reason"] or "Unscheduled"}
    for c in containers:
        if c["state"] == "waiting" and c["reason"] in ("ContainerCreating", "PodInitializing"):
            headline, hint = _WAITING[c["reason"]]
            return {"headline": headline, "hint": hint, "detail": c["message"] or "", "reason": c["reason"]}
    warning = next((e for e in events if e["type"] == "Warning"), None)
    if warning:
        return {"headline": "Kubernetes reports a problem", "hint": "See the events below.", "detail": warning["message"], "reason": warning["reason"] or None}
    return {"headline": "No problem found", "hint": None, "detail": "", "reason": None}


def build_pod_diagnosis(pod: Any, events: List[Any]) -> Dict[str, Any]:
    status = pod.status
    containers = [_container(c, True) for c in (status.init_container_statuses or [])] + [
        _container(c, False) for c in (status.container_statuses or [])
    ]
    conditions = [
        {"type": c.type, "status": c.status, "reason": _s(c.reason), "message": _s(c.message)}
        for c in (status.conditions or [])
    ]
    evs = _events(events)
    diag = _diagnose(containers, conditions, evs)
    return {
        "pod": pod.metadata.name,
        "namespace": pod.metadata.namespace,
        "phase": status.phase,
        **diag,
        "containers": containers,
        "conditions": conditions,
        "events": evs,
    }


def fetch_pod_diagnosis(v1: Any, namespace: str, pod_name: str) -> Dict[str, Any]:
    """Read the pod and its events (two cheap calls). A failing events read is not fatal."""
    pod = v1.read_namespaced_pod(name=pod_name, namespace=namespace)
    try:
        res = v1.list_namespaced_event(
            namespace=namespace,
            field_selector=f"involvedObject.name={pod_name},involvedObject.kind=Pod",
        )
        events = list(res.items)
    except ApiException:
        events = []
    return build_pod_diagnosis(pod, events)
