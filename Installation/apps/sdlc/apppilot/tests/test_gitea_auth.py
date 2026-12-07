import pytest
import respx

from apppilot import gitea_auth


def test_scopes_repo_and_org_write():
    assert gitea_auth.SCOPES == ["write:repository", "write:organization"]


async def test_mint_session_token_success(monkeypatch):
    monkeypatch.setattr(gitea_auth, "GITEA_USER", "apppilot-bot")
    monkeypatch.setattr(gitea_auth, "GITEA_PASSWORD", "hunter2")

    async with respx.mock(assert_all_called=True) as router:
        route = router.post(f"{gitea_auth.GITEA_URL}/api/v1/users/apppilot-bot/tokens").respond(
            201, json={"id": 1, "name": "apppilot-session-abc123", "sha1": "minted-token-value"}
        )
        token = await gitea_auth.mint_session_token("abc123")

    assert token == "minted-token-value"
    sent = route.calls.last.request
    assert sent.headers["authorization"].startswith("Basic ")
    import json as _json

    body = _json.loads(sent.content)
    assert body["name"] == "apppilot-session-abc123"
    assert body["scopes"] == ["write:repository", "write:organization"]


async def test_mint_session_token_uses_gitea_user_not_admin(monkeypatch):
    """AppPilot must mint against GITEA_USER, never GITEA_ADMIN_*."""
    monkeypatch.setattr(gitea_auth, "GITEA_USER", "session-user")
    monkeypatch.setattr(gitea_auth, "GITEA_PASSWORD", "pw")
    assert not hasattr(gitea_auth, "GITEA_ADMIN_USER")
    assert not hasattr(gitea_auth, "GITEA_ADMIN_PASSWORD")

    async with respx.mock(assert_all_called=True) as router:
        router.post(f"{gitea_auth.GITEA_URL}/api/v1/users/session-user/tokens").respond(
            201, json={"sha1": "tok"}
        )
        await gitea_auth.mint_session_token("x")


async def test_mint_session_token_requires_creds(monkeypatch):
    monkeypatch.setattr(gitea_auth, "GITEA_USER", "")
    monkeypatch.setattr(gitea_auth, "GITEA_PASSWORD", "")

    with pytest.raises(RuntimeError, match="GITEA_USER"):
        await gitea_auth.mint_session_token("abc123")
