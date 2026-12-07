import pytest
from fastmcp.exceptions import McpError

from devmcp import gitea_auth
from devmcp.server import GiteaSessionAuthMiddleware


class _FakeFastmcpContext:
    def __init__(self):
        self.state = {}

    async def set_state(self, key, value):
        # Confirmed against a real fastmcp install: set_state is a coroutine —
        # see server.py's GiteaSessionAuthMiddleware.on_initialize.
        self.state[key] = value


class _FakeContext:
    def __init__(self, fastmcp_context):
        self.fastmcp_context = fastmcp_context


async def test_on_initialize_mints_and_stores_token(monkeypatch):
    async def fake_mint(session_id):
        return "minted-token-value"

    monkeypatch.setattr(gitea_auth, "mint_session_token", fake_mint)

    fastmcp_ctx = _FakeFastmcpContext()
    context = _FakeContext(fastmcp_ctx)
    called_next = []

    async def call_next(ctx):
        called_next.append(ctx)
        return "next-result"

    middleware = GiteaSessionAuthMiddleware()
    result = await middleware.on_initialize(context, call_next)

    assert result == "next-result"
    assert called_next == [context]
    assert fastmcp_ctx.state["gitea_pat"] == "minted-token-value"


async def test_on_initialize_raises_mcp_error_when_admin_creds_missing(monkeypatch):
    async def fake_mint(session_id):
        raise RuntimeError("GITEA_ADMIN_USER/GITEA_ADMIN_PASSWORD not configured")

    monkeypatch.setattr(gitea_auth, "mint_session_token", fake_mint)

    fastmcp_ctx = _FakeFastmcpContext()
    context = _FakeContext(fastmcp_ctx)
    call_next_invoked = False

    async def call_next(ctx):
        nonlocal call_next_invoked
        call_next_invoked = True
        return "next-result"

    middleware = GiteaSessionAuthMiddleware()
    with pytest.raises(McpError):
        await middleware.on_initialize(context, call_next)

    assert call_next_invoked is False
    assert "gitea_pat" not in fastmcp_ctx.state


async def test_on_initialize_skips_when_session_not_yet_established():
    """fastmcp's own docs warn the MCP session may not be available during
    initialize — context.fastmcp_context can be falsy. Must not crash."""
    context = _FakeContext(None)

    async def call_next(ctx):
        return "next-result"

    middleware = GiteaSessionAuthMiddleware()
    result = await middleware.on_initialize(context, call_next)

    assert result == "next-result"
