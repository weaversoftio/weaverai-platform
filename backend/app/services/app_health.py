"""One-call health summary for many apps (the v2 Overview page).

Reuses ``get_component_deployment_info`` per app -- so an app's health here always
matches its own page -- but through request-scoped memoised clients, so each
namespace is listed once no matter how many apps live in it. The whole result is
cached briefly and computed by one request at a time.
"""

import logging
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.services.k8s_memo import memo_clients

logger = logging.getLogger(__name__)

TTL_SECONDS = 10.0
MAX_APPS = 60
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
# Keep in sync with frontend/src/v2/podHealth.ts
BAD_POD = re.compile(r"crash|error|fail|imagepull|backoff|evict|oomkill", re.I)

_lock = threading.Lock()
_cache: Dict[Tuple[str, ...], Tuple[float, Dict[str, Dict[str, Any]]]] = {}


def parse_names(raw: Optional[str]) -> List[str]:
    """Valid, de-duplicated component names from a comma-separated string (capped)."""
    seen: List[str] = []
    for part in (raw or "").split(","):
        name = part.strip()
        if name and _NAME.match(name) and name not in seen:
            seen.append(name)
    return seen[:MAX_APPS]


def _fully_ready(ready: Any) -> bool:
    m = re.match(r"^(\d+)/(\d+)$", str(ready or ""))
    if m is None:
        return False
    return int(m.group(2)) > 0 and m.group(1) == m.group(2)


def pod_level(pod: Dict[str, Any]) -> str:
    status = str(pod.get("status") or "")
    reason = str(pod.get("reason") or "")
    if status == "Succeeded":
        return "done"
    if BAD_POD.search(status) or BAD_POD.search(reason):
        return "red"
    return "green" if status == "Running" and _fully_ready(pod.get("ready")) else "yellow"


def summarize_pods(pods: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    pods = list(pods)
    levels = [pod_level(p) for p in pods]
    live = [lv for lv in levels if lv != "done"]
    failing = live.count("red")
    ready = live.count("green")
    if not live:
        level = "unknown"
    elif failing:
        level = "red"
    elif ready == len(live):
        level = "green"
    else:
        level = "yellow"
    return {
        "ready": ready,
        "total": len(live),
        "failing": failing,
        "level": level,
        "reason": _top_reason(pods, levels),
    }


def _top_reason(pods: List[Dict[str, Any]], levels: List[str]) -> Optional[str]:
    """Why the app is not green: a failing pod's reason first, else a not-ready pod's."""
    for wanted in ("red", "yellow"):
        for p, lv in zip(pods, levels):
            if lv == wanted:
                return str(p.get("reason") or p.get("status") or "") or None
    return None


def build_memo_clients(db: Session) -> Tuple[Any, Any]:
    """Fresh request-scoped memoised (CoreV1, AppsV1) clients for the current cluster."""
    from kubernetes import client

    from app.k8s_tls import K8S_VERIFY_SSL
    from app.services import cluster_service

    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise ValueError("No cluster connected")
    cfg = client.Configuration()
    cfg.host = cluster_info["api_url"].rstrip("/")
    cfg.api_key_prefix["authorization"] = "Bearer"
    cfg.api_key["authorization"] = cluster_info["token"]
    cfg.verify_ssl = K8S_VERIFY_SSL
    api_client = client.ApiClient(cfg)
    return memo_clients(client.CoreV1Api(api_client), client.AppsV1Api(api_client))


def _compute(db: Session, names: List[str]) -> Dict[str, Dict[str, Any]]:
    from app.services import cluster_service

    clients = build_memo_clients(db)

    out: Dict[str, Dict[str, Any]] = {}
    for name in names:
        try:
            info = cluster_service.get_component_deployment_info(
                db, name, None, clients=clients, filter_locally=True
            )
            summary = summarize_pods(info.get("pods") or [])
            summary["namespace"] = info.get("namespace")
        except Exception as exc:  # one broken app must not hide the rest
            logger.warning("health summary failed for %s: %s", name, exc)
            summary = {"ready": 0, "total": 0, "failing": 0, "level": "unknown", "reason": None, "namespace": None}
        out[name] = summary
    return out


def get_health_summary(db: Session, names: List[str]) -> Dict[str, Dict[str, Any]]:
    """Cached for TTL_SECONDS; concurrent callers wait for the first computation."""
    key = tuple(sorted(names))
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_SECONDS:
            return hit[1]
        result = _compute(db, names)
        _cache[key] = (time.monotonic(), result)
        # keep the cache from growing with odd name combinations
        if len(_cache) > 32:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        return result


def invalidate() -> None:
    with _lock:
        _cache.clear()
