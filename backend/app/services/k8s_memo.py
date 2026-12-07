"""Request-scoped memo for the Kubernetes list calls repeated once per app.

``cluster_service.get_component_deployment_info`` lists the namespace's pods,
Helm secrets, deployments and statefulsets (and reads a ReplicaSet per pod) for
*every* app. When many apps are summarised in one request, wrap the real clients
in these classes so each distinct call is made once. A fresh instance per
request means nothing is ever stale across requests.
"""

from typing import Any, Callable, Dict, Tuple

from kubernetes.client.rest import ApiException


class _Memo:
    def __init__(self, real: Any, store: Dict[Tuple, Any]):
        self._real = real
        self._store = store

    def _cached(self, key: Tuple, fn: Callable[[], Any]) -> Any:
        if key not in self._store:
            self._store[key] = fn()
        return self._store[key]

    def __getattr__(self, name: str) -> Any:  # everything not memoised
        return getattr(self._real, name)


class MemoCoreV1(_Memo):
    def read_namespace(self, name: str, **kw: Any) -> Any:
        return self._cached(("ns", name), lambda: self._real.read_namespace(name=name, **kw))

    def list_namespaced_pod(self, namespace: str, **kw: Any) -> Any:
        key = ("pods", namespace, tuple(sorted(kw.items())))
        return self._cached(key, lambda: self._real.list_namespaced_pod(namespace=namespace, **kw))

    def list_namespaced_secret(self, namespace: str, **kw: Any) -> Any:
        key = ("secrets", namespace, tuple(sorted(kw.items())))
        return self._cached(key, lambda: self._real.list_namespaced_secret(namespace=namespace, **kw))


class MemoAppsV1(_Memo):
    def list_namespaced_deployment(self, namespace: str, **kw: Any) -> Any:
        key = ("deployments", namespace, tuple(sorted(kw.items())))
        return self._cached(key, lambda: self._real.list_namespaced_deployment(namespace=namespace, **kw))

    def list_namespaced_stateful_set(self, namespace: str, **kw: Any) -> Any:
        key = ("statefulsets", namespace, tuple(sorted(kw.items())))
        return self._cached(key, lambda: self._real.list_namespaced_stateful_set(namespace=namespace, **kw))

    def read_namespaced_replica_set(self, name: str, namespace: str = "", **kw: Any) -> Any:
        """Answer from one list per namespace instead of one read per pod."""
        sets = self._cached(
            ("replicasets", namespace),
            lambda: self._real.list_namespaced_replica_set(namespace=namespace),
        )
        for rs in sets.items:
            if rs.metadata.name == name:
                return rs
        raise ApiException(status=404, reason="Not Found")


def memo_clients(core: Any, apps: Any) -> Tuple[MemoCoreV1, MemoAppsV1]:
    store: Dict[Tuple, Any] = {}
    return MemoCoreV1(core, store), MemoAppsV1(apps, store)
