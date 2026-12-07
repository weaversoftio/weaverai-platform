import pytest
import respx

from devmcp import gitea_auth


async def test_mint_session_token_success(monkeypatch):
    monkeypatch.setattr(gitea_auth, "GITEA_ADMIN_USER", "gitea-admin")
    monkeypatch.setattr(gitea_auth, "GITEA_ADMIN_PASSWORD", "hunter2")

    async with respx.mock(assert_all_called=True) as router:
        route = router.post(f"{gitea_auth.GITEA_URL}/api/v1/users/gitea-admin/tokens").respond(
            201, json={"id": 1, "name": "dev-mcp-session-abc123", "sha1": "minted-token-value"}
        )
        token = await gitea_auth.mint_session_token("abc123")

    assert token == "minted-token-value"
    sent = route.calls.last.request
    assert sent.headers["authorization"].startswith("Basic ")
    import json as _json

    body = _json.loads(sent.content)
    assert body["name"] == "dev-mcp-session-abc123"
    assert body["scopes"] == gitea_auth.SCOPES


async def test_mint_session_token_requires_admin_creds(monkeypatch):
    monkeypatch.setattr(gitea_auth, "GITEA_ADMIN_USER", "")
    monkeypatch.setattr(gitea_auth, "GITEA_ADMIN_PASSWORD", "")

    with pytest.raises(RuntimeError, match="GITEA_ADMIN_USER"):
        await gitea_auth.mint_session_token("abc123")
