import httpx
import pytest
import respx

from devmcp import waip_client
from devmcp.tools import deploy, gitea_repo


async def test_ci_status_no_runs(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs").respond(
            200, json={"workflow_runs": []}
        )
        result = await deploy.ci_status("todo-app", ctx=fake_ctx)
    assert result == {"status": "no_runs"}


async def test_ci_status_returns_latest_run(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs"
        ).respond(200, json={"workflow_runs": [{"id": 42, "status": "completed", "conclusion": "success"}]})
        fake_ctx.set_state("gitea_pat", "session-pat")
        result = await deploy.ci_status("todo-app", ctx=fake_ctx)
    assert result == {"status": "completed", "conclusion": "success", "run_id": 42}
    assert route.calls.last.request.headers["authorization"] == "token session-pat"


async def test_ci_logs_defaults_to_latest_run(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs").respond(
            200, json={"workflow_runs": [{"id": 42, "status": "completed", "conclusion": "failure"}]}
        )
        router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs/42/jobs"
        ).respond(200, json={"jobs": [{"id": 71, "name": "build"}], "total_count": 1})
        router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/jobs/71/logs"
        ).respond(200, text="Step 1/5: FROM python:3.11\nERROR: something broke\n")
        result = await deploy.ci_logs("todo-app", ctx=fake_ctx)
    assert result == {
        "run_id": 42,
        "job_ids": [71],
        "logs": "=== job: build ===\nStep 1/5: FROM python:3.11\nERROR: something broke\n",
    }


async def test_ci_logs_no_runs(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs").respond(
            200, json={"workflow_runs": []}
        )
        result = await deploy.ci_logs("todo-app", ctx=fake_ctx)
    assert result == {"status": "no_runs"}


async def test_ci_logs_explicit_run_id_skips_run_lookup(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs/99/jobs"
        ).respond(200, json={"jobs": [{"id": 12, "name": "deploy"}], "total_count": 1})
        router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/jobs/12/logs"
        ).respond(200, text="ok\n")
        result = await deploy.ci_logs("todo-app", ctx=fake_ctx, run_id=99)
    assert result == {"run_id": 99, "job_ids": [12], "logs": "=== job: deploy ===\nok\n"}


async def test_ci_logs_raises_clear_error_when_run_has_no_jobs(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/runs/99/jobs"
        ).respond(404)
        try:
            await deploy.ci_logs("todo-app", ctx=fake_ctx, run_id=99)
        except RuntimeError as e:
            assert "no jobs found for workflow run 99" in str(e)
        else:
            raise AssertionError("expected RuntimeError")


async def test_status_wraps_components_status():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/status").respond(
            200, json={"installation_state": "completed"}
        )
        result = await deploy.status("todo-app")
    assert result == {"installation_state": "completed"}


async def test_logs_no_pods():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/deployment").respond(
            200, json={"pods": []}
        )
        result = await deploy.logs("todo-app")
    assert result == {"error": "no pods found"}


async def test_logs_fetches_first_pod():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/deployment").respond(
            200, json={"pods": [{"name": "todo-app-abc123"}]}
        )
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/pods/todo-app-abc123/logs"
        ).respond(200, json={"logs": "hello\n"})
        result = await deploy.logs("todo-app", tail_lines=50)
    assert result == {"logs": "hello\n"}


async def test_logs_returns_error_dict_on_http_error():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/deployment").respond(
            200, json={"pods": [{"name": "todo-app-abc123"}]}
        )
        router.get(
            f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/pods/todo-app-abc123/logs"
        ).respond(400, json={"detail": "container app is waiting to start: CrashLoopBackOff"})
        result = await deploy.logs("todo-app", tail_lines=50)
    assert result == {"error": "container app is waiting to start: CrashLoopBackOff"}


# Every test below deploys "weaverai-registry.local/apps/todo-app" — mock the
# registry's tags-list route in each so the new _registry_tag_exists probe
# added to publish() doesn't make a real network call in these existing tests.
_REGISTRY_TAGS_URL = "https://weaverai-registry.local/v2/apps/todo-app/tags/list"
_CLEAR_URL = f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/clear-installation-state"
_STATUS_URL = f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/status"
_STATUS_DONE = {"name": "todo-app", "status": "installed", "installation_state": "completed"}


async def test_publish_first_time_falls_back_to_plain_install():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).respond(200, json={"tags": ["v1"]})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/dev-apps/scaffold").respond(
            200, json={"name": "todo-app"}
        )
        router.post(_CLEAR_URL).respond(200, json={"success": True})
        upgrade_route = router.post(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/install").mock(
            side_effect=[
                httpx.Response(400, json={"detail": "Component 'todo-app' is not installed"}),
                httpx.Response(200, json={"success": True, "component_name": "todo-app"}),
            ]
        )
        router.get(_STATUS_URL).respond(200, json=_STATUS_DONE)
        result = await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v1")

    assert result["install_start"] == {"success": True, "component_name": "todo-app"}
    assert result["status"]["installation_state"] == "completed"
    assert b'"reinstall_upgrade":true' in upgrade_route.calls[0].request.content
    assert b'"reinstall_upgrade"' not in upgrade_route.calls[1].request.content


async def test_publish_upgrades_existing_install():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).respond(200, json={"tags": ["v1", "v2"]})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/dev-apps/scaffold").respond(200, json={})
        router.post(_CLEAR_URL).respond(200, json={"success": True})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/install").respond(
            200, json={"success": True, "component_name": "todo-app"}
        )
        router.get(_STATUS_URL).respond(200, json=_STATUS_DONE)
        result = await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v2")

    assert result["status"]["installation_state"] == "completed"


async def test_publish_reraises_non_400_install_errors():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).respond(200, json={"tags": ["v1"]})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/dev-apps/scaffold").respond(200, json={})
        router.post(_CLEAR_URL).respond(200, json={"success": True})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/install").respond(
            500, json={"detail": "boom"}
        )
        try:
            await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v1")
        except httpx.HTTPStatusError as e:
            assert e.response.status_code == 500
        else:
            raise AssertionError("expected HTTPStatusError")


async def test_publish_raises_when_tag_missing_from_registry():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).respond(200, json={"tags": ["0.1.0", "latest"]})
        # No scaffold/install routes registered — proves publish() bails out
        # before ever calling them when the tag isn't in the registry.
        with pytest.raises(RuntimeError, match="not found in the registry"):
            await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v99")


async def test_publish_proceeds_when_tag_present_in_registry():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).respond(200, json={"tags": ["0.1.0", "v2"]})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/dev-apps/scaffold").respond(200, json={})
        router.post(_CLEAR_URL).respond(200, json={"success": True})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/install").respond(
            200, json={"success": True, "component_name": "todo-app"}
        )
        router.get(_STATUS_URL).respond(200, json=_STATUS_DONE)
        result = await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v2")
    assert result["status"]["installation_state"] == "completed"


async def test_publish_fails_open_when_registry_probe_errors():
    async with respx.mock(assert_all_called=True) as router:
        router.get(_REGISTRY_TAGS_URL).mock(side_effect=httpx.ConnectError("dns fail"))
        router.post(f"{waip_client.WAIP_BASE_URL}/api/dev-apps/scaffold").respond(200, json={})
        router.post(_CLEAR_URL).respond(200, json={"success": True})
        router.post(f"{waip_client.WAIP_BASE_URL}/api/components/todo-app/install").respond(
            200, json={"success": True, "component_name": "todo-app"}
        )
        router.get(_STATUS_URL).respond(200, json=_STATUS_DONE)
        result = await deploy.publish("todo-app", "weaverai-registry.local/apps/todo-app", "v2")
    assert result["status"]["installation_state"] == "completed"
