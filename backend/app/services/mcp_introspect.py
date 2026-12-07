"""Call the MCP `tools/list` endpoint and cache the schema in McpTool rows."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app import models


logger = logging.getLogger(__name__)

# Per the MCP Streamable HTTP transport spec: servers may answer with either
# a plain JSON body or an SSE stream, and a bare tools/list without a prior
# initialize handshake is rejected ("invalid during session initialization").
_MCP_ACCEPT = "application/json, text/event-stream"
_MCP_PROTOCOL_VERSION = "2025-06-18"

# In-cluster installs (kind != external) are bare service URLs with no path;
# the shared mcp-server chart serves streamable-HTTP on /mcp by convention.
# External installs' upstream_url is already the full endpoint - no default needed.
DEFAULT_MCP_PATH = "mcp"


def resolve_target(base_url: str | None, kind: str) -> str:
    base_url = (base_url or "").rstrip("/")
    if kind == "external":
        return base_url
    return f"{base_url}/{DEFAULT_MCP_PATH}"


def parse_rpc_body(resp: httpx.Response) -> dict[str, Any]:
    if "text/event-stream" in resp.headers.get("content-type", ""):
        for line in resp.text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                return json.loads(line[len("data:"):].strip())
        return {}
    return resp.json()


async def fetch_tools(base_url: str, transport: str = "http", *, retries: int = 3,
                     timeout: float = 10.0, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Run the MCP initialize handshake, then tools/list, and return the tool list (or [] on failure)."""
    target = base_url.rstrip("/")
    base_headers = {"Accept": _MCP_ACCEPT, **(headers or {})}
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                init_resp = await client.post(target, headers=base_headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": _MCP_PROTOCOL_VERSION, "capabilities": {},
                               "clientInfo": {"name": "weaverai-platform", "version": "1.0"}},
                })
                init_resp.raise_for_status()
                session_headers = dict(base_headers)
                session_id = init_resp.headers.get("Mcp-Session-Id")
                if session_id:
                    session_headers["Mcp-Session-Id"] = session_id

                await client.post(target, headers=session_headers,
                                   json={"jsonrpc": "2.0", "method": "notifications/initialized"})

                list_resp = await client.post(target, headers=session_headers, json={
                    "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
                })
                list_resp.raise_for_status()
                data = parse_rpc_body(list_resp)
                tools = (data.get("result") or {}).get("tools") or []
                return [
                    {"name": t.get("name") or "",
                     "description": t.get("description") or "",
                     "schema": t.get("inputSchema") or {}}
                    for t in tools if t.get("name")
                ]
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                await asyncio.sleep(0.5 * (attempt + 1))
    logger.warning("tools/list failed for %s: %s", base_url, last_err)
    return []


def cache_tools(db: Session, install: models.McpInstall, tools: list[dict[str, Any]]) -> None:
    db.query(models.McpTool).filter_by(install_id=install.id).delete()
    for t in tools:
        db.add(models.McpTool(
            install_id=install.id, tool_name=t["name"],
            description=t.get("description") or "", schema_json=t.get("schema") or {},
        ))
    db.commit()


async def introspect_and_cache(db: Session, install: models.McpInstall, base_url: str,
                               transport: str, headers: dict[str, str] | None = None) -> int:
    tools = await fetch_tools(base_url, transport=transport, headers=headers)
    cache_tools(db, install, tools)
    if not tools:
        install.introspect_error = "tools/list returned no tools"
        db.commit()
    return len(tools)


async def call_tool(base_url: str, tool_name: str, arguments: dict[str, Any], *,
                    timeout: float = 180.0, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """Run the same initialize/notifications/initialized handshake as
    `fetch_tools`, then a `tools/call` POST, returning the raw parsed
    JSON-RPC `result` dict (`{}` if the response has no `result` key).

    Pure MCP-transport plumbing -- this doesn't interpret the shape of the
    tool's result (`structuredContent` vs `content[0].text` vs error) at all;
    that's left to callers (see `assistant_external_mcp.call_dev_mcp_tool`).
    Raises on transport failure (`httpx.HTTPError`) or a malformed response --
    callers that need a never-raise contract must catch around this.
    """
    target = base_url.rstrip("/")
    base_headers = {"Accept": _MCP_ACCEPT, **(headers or {})}
    async with httpx.AsyncClient(timeout=timeout) as client:
        init_resp = await client.post(target, headers=base_headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": _MCP_PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": {"name": "weaverai-platform", "version": "1.0"}},
        })
        init_resp.raise_for_status()
        session_headers = dict(base_headers)
        session_id = init_resp.headers.get("Mcp-Session-Id")
        if session_id:
            session_headers["Mcp-Session-Id"] = session_id

        await client.post(target, headers=session_headers,
                           json={"jsonrpc": "2.0", "method": "notifications/initialized"})

        call_resp = await client.post(target, headers=session_headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        })
        call_resp.raise_for_status()
        data = parse_rpc_body(call_resp)
        return data.get("result") or {}
