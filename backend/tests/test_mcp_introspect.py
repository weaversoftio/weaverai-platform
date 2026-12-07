import json

import pytest
import respx
import httpx
from app.services import mcp_introspect


@pytest.mark.asyncio
async def test_introspect_parses_tools_list():
    with respx.mock(base_url="http://svc.test") as r:
        r.post("/").mock(return_value=httpx.Response(200, json={
            "jsonrpc": "2.0", "id": 1,
            "result": {"tools": [
                {"name": "ping", "description": "p", "inputSchema": {"type": "object"}},
                {"name": "echo", "description": "e", "inputSchema": {"type": "object"}},
            ]},
        }))
        tools = await mcp_introspect.fetch_tools("http://svc.test", transport="http")
        assert [t["name"] for t in tools] == ["ping", "echo"]


@pytest.mark.asyncio
async def test_introspect_returns_empty_on_error():
    with respx.mock(base_url="http://svc.test") as r:
        r.post("/").mock(return_value=httpx.Response(500, text="boom"))
        tools = await mcp_introspect.fetch_tools("http://svc.test", transport="http", retries=1)
        assert tools == []


@pytest.mark.asyncio
async def test_introspect_performs_initialize_handshake_and_forwards_session():
    """Real streamable-HTTP servers reject a bare tools/list before initialize."""
    def _responder(request):
        body = json.loads(request.content)
        method = body.get("method")
        if method == "initialize":
            assert request.headers.get("accept") == "application/json, text/event-stream"
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {}},
                                   headers={"Mcp-Session-Id": "sess-123"})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            assert request.headers.get("mcp-session-id") == "sess-123"
            return httpx.Response(200, json={
                "jsonrpc": "2.0", "id": body.get("id"),
                "result": {"tools": [{"name": "ping", "description": "", "inputSchema": {}}]},
            })
        raise AssertionError(f"unexpected method {method!r}")

    with respx.mock(base_url="http://svc.test") as r:
        route = r.post("/").mock(side_effect=_responder)
        tools = await mcp_introspect.fetch_tools("http://svc.test", transport="http")
        assert [t["name"] for t in tools] == ["ping"]
        methods = [json.loads(c.request.content).get("method") for c in route.calls]
        assert methods == ["initialize", "notifications/initialized", "tools/list"]


@pytest.mark.asyncio
async def test_introspect_parses_sse_response():
    """Streamable-HTTP servers commonly answer with text/event-stream, not plain JSON."""
    def _responder(request):
        body = json.loads(request.content)
        method = body.get("method")
        if method == "tools/list":
            payload = {"jsonrpc": "2.0", "id": body.get("id"),
                       "result": {"tools": [{"name": "ping", "description": "", "inputSchema": {}}]}}
            sse = f"event: message\ndata: {json.dumps(payload)}\n\n"
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {}})

    with respx.mock(base_url="http://svc.test") as r:
        r.post("/").mock(side_effect=_responder)
        tools = await mcp_introspect.fetch_tools("http://svc.test", transport="http")
        assert [t["name"] for t in tools] == ["ping"]
