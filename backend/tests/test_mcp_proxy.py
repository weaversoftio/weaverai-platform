import respx, httpx, pytest


def _publish_and_install(client, name="echo", kind="http", upstream=None, public=False):
    if kind == "external":
        client.post("/api/mcp/publish-external", json={
            "name": name, "version": "0.1.0", "upstream_url": upstream,
            "manifest": {"transport": "http", "public": public},
        })
    else:
        client.post("/api/mcp/publish", json={
            "name": name, "version": "0.1.0",
            "manifest": {"kind": "http", "transport": "http", "image": "x", "public": public},
        })
    return client


def test_proxy_forwards_to_external(client, monkeypatch, catalog_root):
    """upstream_url is already the full endpoint - the proxy must not force a trailing
    slash onto it (that turns a bare hit into a 307 the proxy client won't follow)."""
    _publish_and_install(client, name="ctx7", kind="external",
                         upstream="https://up.test/mcp", public=True)
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)
    client.post("/api/mcp/ctx7/install")

    with respx.mock(base_url="https://up.test") as r:
        route = r.post("/mcp").mock(return_value=httpx.Response(200, json={"ok": True}))
        resp = client.post("/api/mcp-proxy/ctx7/", json={"method": "tools/list"})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}
        assert route.called


def test_proxy_defaults_internal_service_path_to_mcp(client, monkeypatch, catalog_root, mcp_sync_background):
    """In-cluster installs are bare service URLs with no path; the shared mcp-server
    chart serves streamable-HTTP on /mcp, so an empty client path must default there."""
    _publish_and_install(client, name="echo", kind="http", public=True)
    from app.services import mcp_catalog
    def _fake_dispatch(*a, **kw): return "http://svc.test", "ready"
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fake_dispatch)
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)
    client.post("/api/mcp/echo/install")

    with respx.mock(base_url="http://svc.test") as r:
        route = r.post("/mcp").mock(return_value=httpx.Response(200, text="ok"))
        resp = client.post("/api/mcp-proxy/echo/", content=b'{"x":1}')
        assert resp.status_code == 200
        assert route.called


def test_proxy_forwards_upstream_session_header(client, monkeypatch, catalog_root, mcp_sync_background):
    """Stateful MCP servers return Mcp-Session-Id on initialize; callers need it
    echoed back to send on subsequent calls, or every call looks like a fresh session."""
    _publish_and_install(client, name="echo", kind="http", public=True)
    from app.services import mcp_catalog
    def _fake_dispatch(*a, **kw): return "http://svc.test", "ready"
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fake_dispatch)
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)
    client.post("/api/mcp/echo/install")

    with respx.mock(base_url="http://svc.test") as r:
        r.post("/mcp").mock(return_value=httpx.Response(
            200, json={"ok": True}, headers={"Mcp-Session-Id": "sess-123"},
        ))
        resp = client.post("/api/mcp-proxy/echo/", content=b'{"x":1}')
        assert resp.status_code == 200
        assert resp.headers.get("mcp-session-id") == "sess-123"


def test_proxy_audit_captures_tool_call_name(client, monkeypatch, catalog_root, mcp_sync_background, db_session):
    """audit rows must record which tool ran, not just that a call happened --
    kubernetes-mcp-server-style entries can pods_exec/resources_delete cluster-wide,
    so 'a POST succeeded' with no tool name is not a usable trail."""
    _publish_and_install(client, name="echo", kind="http", public=True)
    from app.services import mcp_catalog
    def _fake_dispatch(*a, **kw): return "http://svc.test", "ready"
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fake_dispatch)
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)
    client.post("/api/mcp/echo/install")

    with respx.mock(base_url="http://svc.test") as r:
        r.post("/mcp").mock(return_value=httpx.Response(200, json={"ok": True}))
        resp = client.post("/api/mcp-proxy/echo/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "pods_delete", "arguments": {}},
        })
        assert resp.status_code == 200

    from app import models
    row = db_session.query(models.McpAuditLog).filter_by(entry_name="echo").order_by(
        models.McpAuditLog.id.desc()
    ).first()
    assert row.tool == "pods_delete"


def test_proxy_passes_through_explicit_path_for_internal_service(client, monkeypatch, catalog_root, mcp_sync_background):
    """An explicit sub-path (e.g. /healthz, /metrics) must still forward verbatim."""
    _publish_and_install(client, name="echo", kind="http", public=True)
    from app.services import mcp_catalog
    def _fake_dispatch(*a, **kw): return "http://svc.test", "ready"
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fake_dispatch)
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)
    client.post("/api/mcp/echo/install")

    with respx.mock(base_url="http://svc.test") as r:
        route = r.post("/healthz").mock(return_value=httpx.Response(200, text="ok"))
        resp = client.post("/api/mcp-proxy/echo/healthz", content=b'{}')
        assert resp.status_code == 200
        assert route.called
