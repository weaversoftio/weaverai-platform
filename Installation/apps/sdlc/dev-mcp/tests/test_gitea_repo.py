import json

import respx

from devmcp.tools import gitea_repo


async def test_create_repo_success():
    async with respx.mock(assert_all_called=True) as router:
        route_org = router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs").respond(201, json={})
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs/{gitea_repo.ORG}/repos").respond(
            201, json={"full_name": f"{gitea_repo.ORG}/todo-app"}
        )
        result = await gitea_repo.create_repo("todo-app", token="session-pat")
    assert result["full_name"] == f"{gitea_repo.ORG}/todo-app"
    assert route_org.calls.last.request.headers["authorization"] == "token session-pat"


async def test_create_repo_already_exists_is_ok():
    async with respx.mock(assert_all_called=True) as router:
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs").respond(422)  # org already exists
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs/{gitea_repo.ORG}/repos").respond(409)
        result = await gitea_repo.create_repo("todo-app", token="session-pat")
    assert result == {"full_name": f"{gitea_repo.ORG}/todo-app", "already_existed": True}


async def test_set_repo_secret_sends_plain_data_body():
    async with respx.mock(assert_all_called=True) as router:
        route = router.put(
            f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/actions/secrets/WAIP_TOKEN"
        ).respond(201)
        await gitea_repo.set_repo_secret("todo-app", "WAIP_TOKEN", "wpat_abc123", token="session-pat")
    body = json.loads(route.calls.last.request.content)
    assert body == {"data": "wpat_abc123"}
    assert route.calls.last.request.headers["authorization"] == "token session-pat"


async def test_project_create_rejects_invalid_name_before_creating_repo(fake_ctx, monkeypatch):
    """Regression test: project_create used to create the Gitea repo+secret
    before the backend's stricter name validation ran (inside the later
    scaffold HTTP call), leaving an orphaned repo behind on a rejected name."""
    calls = []

    async def _spy_create_repo(name, token):
        calls.append(name)
        return {}

    monkeypatch.setattr(gitea_repo, "create_repo", _spy_create_repo)

    try:
        await gitea_repo.project_create("Bad_Name", "fastapi", fake_ctx)
        assert False, "expected invalid name to raise"
    except ValueError:
        pass
    assert calls == []


async def test_project_create_derives_registry_host_from_scaffold_response(workspace_root, fake_ctx, monkeypatch):
    """Regression test: project_create used to hardcode 'weaverai-registry.local'
    into the scaffold request's image_repository regardless of an admin-renamed
    registry. It should omit image_repository (letting the backend resolve the
    real Cluster.default_image_registry) and pass that resolved host to CI via
    a REGISTRY_HOST repo secret instead."""

    async def _fake_create_repo(name, token):
        return {"full_name": f"apps/{name}"}

    secret_calls = []

    async def _fake_set_repo_secret(name, secret_name, value, token):
        secret_calls.append((secret_name, value))

    scaffold_requests = []

    async def _fake_waip_request(method, path, **kwargs):
        scaffold_requests.append(kwargs.get("json"))
        return {
            "name": "todo-app",
            "category": "custom",
            "entry_dir": "/tmp/x",
            "httproute_hostname": "todo-app.example.com",
            "image_repository": "my-registry.example.com/apps/todo-app",
        }

    async def _fake_commit_and_push(*args, **kwargs):
        return {"ok": True}

    monkeypatch.setattr(gitea_repo, "create_repo", _fake_create_repo)
    monkeypatch.setattr(gitea_repo, "set_repo_secret", _fake_set_repo_secret)
    monkeypatch.setattr(gitea_repo, "waip_request", _fake_waip_request)
    monkeypatch.setattr(gitea_repo.vcs, "commit_and_push", _fake_commit_and_push)

    await gitea_repo.project_create("todo-app", "fastapi", fake_ctx)

    assert "image_repository" not in scaffold_requests[0]
    assert ("REGISTRY_HOST", "my-registry.example.com") in secret_calls


async def test_project_create_sets_registry_auth_secrets_when_configured(
    workspace_root, fake_ctx, monkeypatch
):
    """When dev-mcp has REGISTRY_USERNAME/PASSWORD, project_create must ship
    them as Gitea Actions secrets so kaniko can push to a private Zot."""

    async def _fake_create_repo(name, token):
        return {"full_name": f"apps/{name}"}

    secret_calls = []

    async def _fake_set_repo_secret(name, secret_name, value, token):
        secret_calls.append((secret_name, value))

    async def _fake_waip_request(method, path, **kwargs):
        return {
            "name": "todo-app",
            "category": "custom",
            "entry_dir": "/tmp/x",
            "httproute_hostname": "todo-app.example.com",
            "image_repository": "weaverai-registry.local/apps/todo-app",
        }

    async def _fake_commit_and_push(*args, **kwargs):
        return {"ok": True}

    monkeypatch.setenv("REGISTRY_USERNAME", "zot-admin")
    monkeypatch.setenv("REGISTRY_PASSWORD", "secret-pass")
    monkeypatch.setattr(gitea_repo, "create_repo", _fake_create_repo)
    monkeypatch.setattr(gitea_repo, "set_repo_secret", _fake_set_repo_secret)
    monkeypatch.setattr(gitea_repo, "waip_request", _fake_waip_request)
    monkeypatch.setattr(gitea_repo.vcs, "commit_and_push", _fake_commit_and_push)

    await gitea_repo.project_create("todo-app", "fastapi", fake_ctx)

    assert ("REGISTRY_USERNAME", "zot-admin") in secret_calls
    assert ("REGISTRY_PASSWORD", "secret-pass") in secret_calls


async def test_create_repo_uses_distinct_token_per_call():
    """Two sessions calling create_repo must never share a token — the whole
    point of minting per-session instead of one static module-level PAT."""
    async with respx.mock(assert_all_called=True) as router:
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs").respond(201, json={})
        route_repo = router.post(f"{gitea_repo.GITEA_URL}/api/v1/orgs/{gitea_repo.ORG}/repos").respond(
            201, json={"full_name": f"{gitea_repo.ORG}/todo-app"}
        )
        await gitea_repo.create_repo("todo-app", token="token-a")
        await gitea_repo.create_repo("todo-app", token="token-b")
    assert route_repo.calls[0].request.headers["authorization"] == "token token-a"
    assert route_repo.calls[1].request.headers["authorization"] == "token token-b"
