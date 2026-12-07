"""AppPilot lifecycle tools — must hit /api/apppilot paths only."""

import httpx
import pytest
import respx

from apppilot import waip_client
from apppilot.tools import apps


async def test_app_list_uses_apppilot_path():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/apppilot/apps").respond(
            200, json=[{"name": "todo", "category": "custom"}]
        )
        result = await apps.app_list()
    assert result == [{"name": "todo", "category": "custom"}]


async def test_app_status_uses_apppilot_path():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/apppilot/apps/todo/status").respond(
            200, json={"installation_state": "completed"}
        )
        result = await apps.app_status("todo")
    assert result == {"installation_state": "completed"}


async def test_app_logs_uses_apppilot_path():
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(f"{waip_client.WAIP_BASE_URL}/api/apppilot/apps/todo/logs").respond(
            200, json={"logs": "hello"}
        )
        result = await apps.app_logs("todo", tail_lines=50)
    assert result == {"logs": "hello"}
    assert route.calls.last.request.url.params["tail_lines"] == "50"


async def test_app_deploy_hits_apppilot_paths_only(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def fake_waip(method, path, **kwargs):
        calls.append((method, path))
        if path.endswith("/scaffold"):
            return {
                "name": "todo",
                "image_repository": "reg.local/apps/todo",
                "httproute_hostname": "todo.example.com",
            }
        if path.endswith("/clear-installation-state"):
            return {}
        if path.endswith("/install"):
            body = kwargs.get("json") or {}
            assert "NAMESPACE" not in (body.get("variables") or {})
            assert set((body.get("variables") or {}).keys()) <= {"IMAGE_TAG", "IMAGE_REPOSITORY"}
            if body.get("reinstall_upgrade"):
                raise httpx.HTTPStatusError(
                    "bad",
                    request=httpx.Request("POST", path),
                    response=httpx.Response(400, json={"detail": "not installed"}),
                )
            return {"status": "started"}
        if path.endswith("/status"):
            return {"installation_state": "completed"}
        raise AssertionError(f"unexpected path: {method} {path}")

    monkeypatch.setattr(apps, "waip_request", fake_waip)
    # Speed up: no real sleep
    monkeypatch.setattr(apps.asyncio, "sleep", _async_noop)

    result = await apps.app_deploy(
        "todo",
        image_repository="reg.local/apps/todo",
        image_tag="abc123",
        port=8080,
    )
    assert result["status"]["installation_state"] == "completed"
    paths = [p for _, p in calls]
    assert all(p.startswith("/api/apppilot/") for p in paths)
    assert not any("/api/components" in p or "/api/dev-apps" in p for p in paths)
    assert "/api/apppilot/apps/todo/scaffold" in paths
    assert "/api/apppilot/apps/todo/install" in paths
    assert "/api/apppilot/apps/todo/status" in paths


async def test_app_delete_calls_apppilot_then_gitea(fake_ctx, monkeypatch):
    waip_calls: list[tuple[str, str]] = []

    async def fake_waip(method, path, **kwargs):
        waip_calls.append((method, path))
        assert path == "/api/apppilot/apps/todo"
        assert method == "DELETE"
        return {"name": "todo", "deleted": True}

    deleted_repos: list[str] = []

    async def fake_delete_repo(name, token):
        deleted_repos.append((name, token))

    monkeypatch.setattr(apps, "waip_request", fake_waip)
    monkeypatch.setattr(apps, "delete_repo", fake_delete_repo)
    fake_ctx.set_state("gitea_pat", "session-pat")

    result = await apps.app_delete("todo", fake_ctx)
    assert result["waip"] == {"name": "todo", "deleted": True}
    assert waip_calls == [("DELETE", "/api/apppilot/apps/todo")]
    assert deleted_repos == [("todo", "session-pat")]


def test_ci_workflow_uses_waip_base_url_secret():
    from pathlib import Path

    common = Path(__file__).resolve().parents[1] / "src" / "templates" / "common"
    for name in ("ci.yml", "build.yml"):
        wf = (common / name).read_text(encoding="utf-8")
        assert "secrets.WAIP_BASE_URL" in wf
        assert "runs-on: kaniko" in wf
        assert "uses: actions/setup-node" not in wf
        assert "concurrency:" in wf


def test_seed_files_include_both_workflows_and_react_plugin():
    files = apps._seed_files("react")
    assert ".gitea/workflows/ci.yml" in files
    assert ".gitea/workflows/build.yml" in files
    assert "runs-on: kaniko" in files[".gitea/workflows/ci.yml"]
    assert "runs-on: kaniko" in files[".gitea/workflows/build.yml"]
    assert "uses: actions/setup-node" not in files[".gitea/workflows/build.yml"]
    assert "@vitejs/plugin-react" in files["package.json"]
    assert "weaverai-registry.local" in files["Dockerfile"] or "REGISTRY_HOST" in files["Dockerfile"]
    assert "node:20-alpine" not in files["Dockerfile"]


async def test_app_create_writes_waip_base_url_secret(fake_ctx, monkeypatch, tmp_path):
    secrets: list[tuple[str, str]] = []

    async def fake_create_repo(name, token):
        return {"full_name": f"apps/{name}"}

    async def fake_set_repo_secret(name, secret_name, value, token):
        secrets.append((secret_name, value))

    async def fake_waip(method, path, **kwargs):
        assert path.endswith("/scaffold")
        return {"name": "todo", "image_repository": "reg.local/apps/todo"}

    async def fake_registry(name, registry_host, token):
        return None

    async def fake_checkout(name):
        return tmp_path

    async def fake_push(*_a, **_k):
        return {"pushed": True}

    monkeypatch.setattr(apps, "create_repo", fake_create_repo)
    monkeypatch.setattr(apps, "set_repo_secret", fake_set_repo_secret)
    monkeypatch.setattr(apps, "waip_request", fake_waip)
    monkeypatch.setattr(apps, "_set_registry_secrets", fake_registry)
    monkeypatch.setattr(apps.workspace, "_ensure_checked_out_empty", fake_checkout)
    monkeypatch.setattr(apps.vcs, "commit_and_push", fake_push)
    monkeypatch.setenv("WAIP_TOKEN", "test-token")
    monkeypatch.setenv("WAIP_BASE_URL", "http://weaverai-platform-backend.platform.svc:9000")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await apps.app_create("todo", "react", fake_ctx)
    names = {n: v for n, v in secrets}
    assert names["WAIP_TOKEN"] == "test-token"
    assert names["WAIP_BASE_URL"] == "http://weaverai-platform-backend.platform.svc:9000"


async def test_app_create_skips_reseed_when_repo_exists(fake_ctx, monkeypatch, tmp_path):
    seeded: list[str] = []

    async def fake_create_repo(name, token):
        return {"full_name": f"apps/{name}", "already_existed": True}

    async def fake_set_repo_secret(name, secret_name, value, token):
        return None

    async def fake_waip(method, path, **kwargs):
        return {"name": "todo", "image_repository": "reg.local/apps/todo"}

    async def fake_registry(name, registry_host, token):
        return None

    async def fake_checkout(name):
        seeded.append(name)
        return tmp_path

    async def fake_push(*_a, **_k):
        seeded.append("push")
        return {"ok": True}

    monkeypatch.setattr(apps, "create_repo", fake_create_repo)
    monkeypatch.setattr(apps, "set_repo_secret", fake_set_repo_secret)
    monkeypatch.setattr(apps, "waip_request", fake_waip)
    monkeypatch.setattr(apps, "_set_registry_secrets", fake_registry)
    monkeypatch.setattr(apps.workspace, "_ensure_checked_out_empty", fake_checkout)
    monkeypatch.setattr(apps.vcs, "commit_and_push", fake_push)
    fake_ctx.set_state("gitea_pat", "session-pat")

    result = await apps.app_create("todo", "react", fake_ctx)
    assert seeded == []
    assert result["push"] == {"ok": True, "skipped": "repo already exists"}


async def test_ci_status_uses_gitea_pat(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(
            f"{apps.GITEA_URL}/api/v1/repos/{apps.ORG}/todo/actions/runs"
        ).respond(200, json={"workflow_runs": [{"id": 42, "status": "completed", "conclusion": "success"}]})
        fake_ctx.set_state("gitea_pat", "session-pat")
        result = await apps.ci_status("todo", ctx=fake_ctx)
    assert result == {"status": "completed", "conclusion": "success", "run_id": 42}
    assert route.calls.last.request.headers["authorization"] == "token session-pat"


async def _async_noop(*_a, **_k):
    return None
