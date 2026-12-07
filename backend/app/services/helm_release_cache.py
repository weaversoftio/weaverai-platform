"""Short-lived cache of installed Helm release names, per cluster + namespace.

"Is component X installed?" is answered by looking for its Helm release secret
(``sh.helm.release.v1.<release>.vN``). Listing those secrets is expensive (each
carries the full release payload, for every revision) and the catalog listing
endpoints used to repeat it once per component. This lists once per namespace
and reuses the result for a few seconds.

Installs/uninstalls call :func:`invalidate` when a pipeline task finishes, so a
change made through the platform shows up immediately.
"""

import threading
import time
from typing import Dict, FrozenSet, Iterable, Tuple

_PREFIX = "sh.helm.release.v1."
TTL_SECONDS = 15.0

_lock = threading.Lock()
_cache: Dict[Tuple[str, str], Tuple[float, FrozenSet[str]]] = {}


def _release_names(secret_names) -> FrozenSet[str]:
    names = set()
    for raw in secret_names:
        name = (raw or "").lower()
        if not name.startswith(_PREFIX):
            continue
        remaining = name[len(_PREFIX):]
        last_dot = remaining.rfind(".")
        if last_dot <= 0:
            continue
        names.add(remaining[:last_dot])
    return frozenset(names)


# Ask the API server for object metadata only: a Helm release secret carries the whole
# gzipped release (often hundreds of KB per revision), but only its name matters here.
_METADATA_ACCEPT = "application/json;as=PartialObjectMetadataList;g=meta.k8s.io;v=v1,application/json"


def _release_secret_names(api_client, namespace: str) -> Iterable[str]:
    """Names of the Helm release secrets in ``namespace``.

    Uses a metadata-only request, and falls back to the regular (full) listing if the
    client or server does not support it. Raises whatever the full listing raises.
    """
    from kubernetes import client

    try:
        data = api_client.call_api(
            "/api/v1/namespaces/{namespace}/secrets",
            "GET",
            path_params={"namespace": namespace},
            query_params=[("labelSelector", "owner=helm")],
            header_params={"Accept": _METADATA_ACCEPT},
            response_type="object",
            auth_settings=["BearerToken"],
            _return_http_data_only=True,
            _preload_content=True,
        )
        return [item["metadata"]["name"] for item in data["items"]]
    except Exception:
        secrets = client.CoreV1Api(api_client).list_namespaced_secret(
            namespace=namespace, label_selector="owner=helm"
        )
        return [s.metadata.name for s in secrets.items]


def get_installed_releases(api_client, namespace: str) -> FrozenSet[str]:
    """Lower-cased Helm release names in ``namespace``.

    Raises whatever the Kubernetes client raises; failures are never cached.
    """
    host = getattr(getattr(api_client, "configuration", None), "host", "") or ""
    key = (host, namespace)
    # One lock across keys: concurrent requests for the same namespace wait for
    # the first fetch and reuse it instead of all hitting the API server.
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_SECONDS:
            return hit[1]
        names = _release_names(_release_secret_names(api_client, namespace))
        _cache[key] = (time.monotonic(), names)
        return names


def invalidate() -> None:
    with _lock:
        _cache.clear()
