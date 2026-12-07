"""apppilot — remote MCP tool server for the AppPilot app lifecycle.

Narrow surface: create/list/status/logs/deploy/build/delete + CI helpers +
workspace edit/commit. No run_bash, no S3/registry browsing, no PR review.
Alongside (not a replacement for) Installation/apps/sdlc/dev-mcp.

Run via `python -m apppilot` (see __main__.py), never as `python server.py`
directly — running this file as __main__ would import it a second time under
the name `apppilot.server` when tools/*.py do `from ..server import mcp`,
creating two separate FastMCP instances.
"""

import uuid

from fastmcp import FastMCP
from fastmcp.exceptions import McpError
from fastmcp.server.middleware import Middleware

from . import gitea_auth

mcp = FastMCP("app-pilot")


class GiteaSessionAuthMiddleware(Middleware):
    """Mints a fresh Gitea PAT per MCP session on `initialize`.

    Stored in this session's Context state — tools pull it via
    ctx.get_state("gitea_pat"). Minted eagerly, before call_next(), so a
    misconfigured/unreachable Gitea fails the client's initialize call
    itself rather than every subsequent tool call failing with a 401.
    """

    async def on_initialize(self, context, call_next):
        if context.fastmcp_context:
            try:
                token = await gitea_auth.mint_session_token(uuid.uuid4().hex)
            except RuntimeError as e:
                raise McpError(code=-32000, message=str(e))
            await context.fastmcp_context.set_state("gitea_pat", token)
        return await call_next(context)


def build() -> FastMCP:
    # Importing tool modules registers their @mcp.tool decorators.
    # vcs is used by apps/workspace but is not itself a tool module.
    from .tools import apps, workspace  # noqa: F401

    mcp.add_middleware(GiteaSessionAuthMiddleware())
    return mcp
