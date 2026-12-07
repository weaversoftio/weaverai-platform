"""dev-mcp — remote MCP tool server for scaffolding, iterating on, and shipping
agent-built apps. Pure tool provider: no embedded model, no OAuth — the remote
agent supplies its own model (mirrors waip_mcp's server.py structure).

Run via `python -m devmcp` (see __main__.py), never as `python server.py`
directly — running this file as __main__ would import it a second time under
the name `devmcp.server` when tools/*.py do `from ..server import mcp`,
creating two separate FastMCP instances (the one @mcp.tool decorators register
against, and a different one __main__ calls .run() on) so registered tools
would silently never appear. waip-mcp avoids this the same way via its own
__main__.py.
"""

import uuid

from fastmcp import FastMCP
from fastmcp.exceptions import McpError
from fastmcp.server.middleware import Middleware

from . import gitea_auth

mcp = FastMCP("dev-mcp")


class GiteaSessionAuthMiddleware(Middleware):
    """Mints a fresh Gitea PAT per MCP session on `initialize`, instead of
    dev-mcp reading one static PAT a human had to create by hand. Stored in
    this session's Context state — tools pull it via ctx.get_state("gitea_pat")
    instead of a module-level constant (see tools/gitea_repo.py, vcs.py).

    Minted eagerly, before call_next(), so a misconfigured/unreachable Gitea
    fails the client's initialize call itself with a clear error, rather than
    every subsequent tool call failing individually with a confusing 401.

    context.fastmcp_context can be falsy while the session is still being
    established (per fastmcp's own middleware docs) — skip rather than crash;
    call_next still runs, tools just won't find a token in that case.
    """

    async def on_initialize(self, context, call_next):
        if context.fastmcp_context:
            try:
                token = await gitea_auth.mint_session_token(uuid.uuid4().hex)
            except RuntimeError as e:
                raise McpError(code=-32000, message=str(e))
            # Confirmed against a real fastmcp install: set_state is a coroutine here
            # too (unlike what the middleware docs suggested), so it must be awaited —
            # otherwise the token silently never lands in context state and every
            # gitea_repo tool call in this session finds gitea_pat missing.
            await context.fastmcp_context.set_state("gitea_pat", token)
        return await call_next(context)


def build() -> FastMCP:
    # Importing tool modules registers their @mcp.tool decorators.
    from .tools import workspace, gitea_repo, gitea_review, deploy, s3, registry, git_ops  # noqa: F401

    mcp.add_middleware(GiteaSessionAuthMiddleware())
    return mcp
