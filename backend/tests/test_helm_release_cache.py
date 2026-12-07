from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services import component_service, helm_release_cache as hrc


def _secret(name):
    return SimpleNamespace(metadata=SimpleNamespace(name=name))


def _api_client(host="https://k8s"):
    return SimpleNamespace(configuration=SimpleNamespace(host=host))


@pytest.fixture(autouse=True)
def _clear():
    hrc.invalidate()
    yield
    hrc.invalidate()


def _patched_v1(names):
    v1 = MagicMock()
    v1.list_namespaced_secret.return_value = SimpleNamespace(
        items=[_secret(n) for n in names]
    )
    return v1


def test_parses_release_names_across_revisions_and_dotted_names():
    v1 = _patched_v1(
        [
            "sh.helm.release.v1.open-webui.v1",
            "sh.helm.release.v1.open-webui.v2",
            "sh.helm.release.v1.my.dotted.release.v7",
            "SH.HELM.RELEASE.V1.Upper.v1",
            "some-other-secret",
            "sh.helm.release.v1.nodot",
        ]
    )
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        got = hrc.get_installed_releases(_api_client(), "apps")
    assert got == {"open-webui", "my.dotted.release", "upper"}


def test_one_list_call_per_namespace_within_ttl():
    v1 = _patched_v1(["sh.helm.release.v1.a.v1"])
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        for _ in range(20):
            hrc.get_installed_releases(_api_client(), "apps")
        hrc.get_installed_releases(_api_client(), "other")
    assert v1.list_namespaced_secret.call_count == 2


def test_cache_expires_and_invalidate_clears():
    v1 = _patched_v1(["sh.helm.release.v1.a.v1"])
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        hrc.get_installed_releases(_api_client(), "apps")
        with patch.object(hrc.time, "monotonic", return_value=1e9):
            hrc.get_installed_releases(_api_client(), "apps")  # expired
        assert v1.list_namespaced_secret.call_count == 2
        hrc.invalidate()
        hrc.get_installed_releases(_api_client(), "apps")
    assert v1.list_namespaced_secret.call_count == 3


def test_failures_are_not_cached():
    v1 = MagicMock()
    v1.list_namespaced_secret.side_effect = [RuntimeError("boom"), SimpleNamespace(items=[])]
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        with pytest.raises(RuntimeError):
            hrc.get_installed_releases(_api_client(), "apps")
        assert hrc.get_installed_releases(_api_client(), "apps") == frozenset()


def test_checker_uses_shared_listing_and_returns_false_on_error(tmp_path):
    comp_dir = tmp_path / "x"
    comp_dir.mkdir()
    pipeline = {"vars": {"RELEASE_NAME": {"default": "Rel"}, "NAMESPACE": {"default": "apps"}}}
    with patch.object(component_service, "resolve_component_dir", return_value=comp_dir), \
         patch.object(component_service, "parse_pipeline_yaml", return_value=pipeline), \
         patch.object(component_service, "get_installed_releases", return_value=frozenset({"rel"})) as g:
        assert component_service.check_common_bs_component_installed(_api_client(), "x") is True
        assert component_service.check_databases_catalog_component_installed(_api_client(), "x") is True
        assert g.call_args.args[1] == "apps"
    with patch.object(component_service, "resolve_component_dir", return_value=comp_dir), \
         patch.object(component_service, "parse_pipeline_yaml", return_value=pipeline), \
         patch.object(component_service, "get_installed_releases", side_effect=RuntimeError("x")):
        assert component_service.check_common_bs_component_installed(_api_client(), "x") is False


def test_release_changing_tasks_invalidate_cache():
    from app.services import task_executor

    hrc._cache[("h", "ns")] = (1e18, frozenset({"a"}))
    with patch.object(task_executor, "_execute_task_inner", return_value=(True, "ok")):
        task_executor.execute_task({"task": "rollout"}, {}, "u", "t", None)  # type: ignore[arg-type]
        assert hrc._cache
        task_executor.execute_task({"task": "delete_release"}, {}, "u", "t", None)  # type: ignore[arg-type]
    assert not hrc._cache


def _metadata_client(items=None, error=None, host="https://k8s"):
    client = SimpleNamespace(configuration=SimpleNamespace(host=host))
    client.call_api = MagicMock(
        side_effect=error,
        return_value={"items": [{"metadata": {"name": n}} for n in (items or [])]},
    )
    return client


def test_lists_names_only_without_fetching_secret_payloads():
    client = _metadata_client(
        ["sh.helm.release.v1.n8n.v1", "sh.helm.release.v1.n8n.v2", "other"]
    )
    v1 = _patched_v1([])
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        got = hrc.get_installed_releases(client, "apps")
    assert got == {"n8n"}
    v1.list_namespaced_secret.assert_not_called()
    args, kwargs = client.call_api.call_args
    assert args[:2] == ("/api/v1/namespaces/{namespace}/secrets", "GET")
    assert kwargs["path_params"] == {"namespace": "apps"}
    assert kwargs["query_params"] == [("labelSelector", "owner=helm")]
    assert "PartialObjectMetadataList" in kwargs["header_params"]["Accept"]


def test_falls_back_to_the_full_listing_when_the_metadata_request_fails():
    client = _metadata_client(error=RuntimeError("unsupported"))
    v1 = _patched_v1(["sh.helm.release.v1.a.v1"])
    with patch("kubernetes.client.CoreV1Api", return_value=v1):
        assert hrc.get_installed_releases(client, "apps") == {"a"}
    assert v1.list_namespaced_secret.call_count == 1


def test_metadata_listing_is_cached_per_namespace():
    client = _metadata_client(["sh.helm.release.v1.a.v1"])
    for _ in range(20):
        hrc.get_installed_releases(client, "apps")
    assert client.call_api.call_count == 1
