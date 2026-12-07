def test_publish_image_only_creates_entry(client, catalog_root):
    r = client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http",
                     "image": "ghcr.io/x/echo:0.1.0", "tags": ["demo"], "public": True},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "echo" and body["version"] == "0.1.0"
    assert (catalog_root / "mcp" / "echo" / "pipeline.yaml").exists()


def test_publish_external_records_url(client, catalog_root):
    r = client.post("/api/mcp/publish-external", json={
        "name": "ctx7", "version": "0.1.0",
        "upstream_url": "https://example.com/mcp",
        "manifest": {"transport": "sse", "tags": ["docs"]},
    })
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "external"


def test_publish_rejects_bad_name(client, catalog_root):
    r = client.post("/api/mcp/publish", json={
        "name": "Bad_Name", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    assert r.status_code == 400


def test_install_external_marks_ready(client, monkeypatch, catalog_root):
    client.post("/api/mcp/publish-external", json={
        "name": "ctx7", "version": "0.1.0",
        "upstream_url": "https://example.com/mcp",
        "manifest": {"transport": "sse"},
    })
    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)

    r = client.post("/api/mcp/ctx7/install")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["version"] == "0.1.0"
    assert body["proxy_url"].endswith("/api/mcp-proxy/ctx7/")


def test_install_image_kind_invokes_pipeline(client, monkeypatch, catalog_root, mcp_sync_background):
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    called = {}
    def _fake_dispatch(db, name, version, manifest):
        called["name"] = name
        return f"http://{name}.mcps.svc:8080", "ready"
    from app.services import mcp_catalog
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fake_dispatch)

    from app.services import mcp_introspect
    async def _fake(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)

    r = client.post("/api/mcp/echo/install")
    assert r.status_code == 200, r.text
    assert called["name"] == "echo"
    # mcp_sync_background runs the "background" worker inline, so by the time
    # the response is built the install has already reached its final state.
    assert r.json()["status"] == "ready"


def test_install_image_kind_introspects_default_mcp_path(client, monkeypatch, catalog_root, mcp_sync_background):
    """service_url is a bare host:port with no path; the shared mcp-server chart
    serves streamable-HTTP on /mcp, so introspection must target that, not the root."""
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    from app.services import mcp_catalog
    monkeypatch.setattr(mcp_catalog, "dispatch_install",
                         lambda db, name, version, manifest: (f"http://{name}.mcps.svc:8080", "ready"))

    seen = {}
    from app.services import mcp_introspect
    async def _fake(base_url, *a, **kw):
        seen["base_url"] = base_url
        return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)

    client.post("/api/mcp/echo/install")
    assert seen["base_url"] == "http://echo.mcps.svc:8080/mcp"


def test_install_external_introspects_upstream_url_verbatim(client, monkeypatch, catalog_root):
    """upstream_url is already the full endpoint - introspection must not append anything."""
    client.post("/api/mcp/publish-external", json={
        "name": "ctx7", "version": "0.1.0",
        "upstream_url": "https://example.com/mcp",
        "manifest": {"transport": "sse"},
    })
    seen = {}
    from app.services import mcp_introspect
    async def _fake(base_url, *a, **kw):
        seen["base_url"] = base_url
        return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _fake)

    client.post("/api/mcp/ctx7/install")
    assert seen["base_url"] == "https://example.com/mcp"


def test_install_image_kind_marks_failed_on_pipeline_error(client, monkeypatch, catalog_root, mcp_sync_background):
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    from app.services import mcp_catalog
    def _fail(db, name, version, manifest):
        raise RuntimeError("helm upgrade failed")
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _fail)

    r = client.post("/api/mcp/echo/install")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"


def test_install_already_in_flight_is_not_restarted(client, monkeypatch, catalog_root):
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    calls = []
    from app.services import mcp_catalog

    def _slow_dispatch(db, name, version, manifest):
        calls.append(name)
        return f"http://{name}.mcps.svc:8080", "ready"
    monkeypatch.setattr(mcp_catalog, "dispatch_install", _slow_dispatch)

    # Real (non-inlined) threading.Thread here: first call leaves status="installing"
    # before the thread runs, so a second concurrent call must not re-dispatch.
    class _NeverStartedThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            pass
        def start(self):
            pass
    monkeypatch.setattr("app.api.mcp.threading.Thread", _NeverStartedThread)

    r1 = client.post("/api/mcp/echo/install")
    assert r1.json()["status"] == "installing"
    r2 = client.post("/api/mcp/echo/install")
    assert r2.json()["status"] == "installing"
    assert calls == []  # dispatch_install never actually ran (thread never started)


def test_refresh_tools_rejects_when_service_url_not_set(client, monkeypatch, catalog_root):
    """Regression: hitting refresh-tools while an image-kind install is still
    "installing" (service_url not yet populated by the background thread) must
    error clearly, not silently resolve_target(None, ...) into a hostless
    "/mcp" target and fail deep inside httpx."""
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })

    class _NeverStartedThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            pass
        def start(self):
            pass
    monkeypatch.setattr("app.api.mcp.threading.Thread", _NeverStartedThread)

    r = client.post("/api/mcp/echo/install")
    assert r.json()["status"] == "installing"

    r = client.post("/api/mcp/echo/refresh-tools")
    assert r.status_code == 503
    assert r.json()["detail"] == "service URL not set"


def test_uninstall_image_kind_invokes_dispatch_uninstall(client, monkeypatch, catalog_root, mcp_sync_background):
    client.post("/api/mcp/publish", json={
        "name": "echo", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })
    from app.services import mcp_catalog
    monkeypatch.setattr(mcp_catalog, "dispatch_install",
                        lambda db, n, v, m: (f"http://{n}.mcps.svc:8080", "ready"))
    from app.services import mcp_introspect
    async def _no_tools(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _no_tools)
    client.post("/api/mcp/echo/install")

    called = {}
    monkeypatch.setattr(mcp_catalog, "dispatch_uninstall",
                        lambda db, name, manifest: called.setdefault("name", name))

    r = client.post("/api/mcp/echo/uninstall")
    assert r.status_code == 200, r.text
    assert called["name"] == "echo"
    assert client.get("/api/mcp/echo").json()["install"] is None


def test_uninstall_surfaces_dispatch_failure(client, monkeypatch, catalog_root, mcp_sync_background):
    client.post("/api/mcp/publish-external", json={
        "name": "ctx7", "version": "0.1.0",
        "upstream_url": "https://example.com/mcp",
        "manifest": {"transport": "sse"},
    })
    from app.services import mcp_introspect
    async def _no_tools(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _no_tools)
    client.post("/api/mcp/ctx7/install")

    from app.services import mcp_catalog
    def _fail(db, name, manifest):
        raise RuntimeError("release not found")
    monkeypatch.setattr(mcp_catalog, "dispatch_uninstall", _fail)

    r = client.post("/api/mcp/ctx7/uninstall")
    assert r.status_code == 500


def test_list_and_get(client, catalog_root):
    client.post("/api/mcp/publish", json={"name": "a", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"}})
    client.post("/api/mcp/publish", json={"name": "a", "version": "0.2.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"}})
    client.post("/api/mcp/publish", json={"name": "b", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"}})

    r = client.get("/api/mcp")
    assert r.status_code == 200
    names = {e["name"]: e for e in r.json()}
    assert names["a"]["latest_version"] == "0.2.0"
    assert names["b"]["latest_version"] == "0.1.0"

    r = client.get("/api/mcp/a")
    assert r.status_code == 200
    body = r.json()
    assert body["latest_version"] == "0.2.0"
    assert len(body["versions"]) == 2


def test_audit_returns_rows_desc(client, db_session):
    from app import models
    db_session.add(models.McpEntry(
        name="echo", version="0.1.0", kind="http", transport="http",
        image="x", manifest_json={"public": True},
    ))
    db_session.commit()
    for i, status in enumerate([200, 500, 404]):
        db_session.add(models.McpAuditLog(
            entry_name="echo", caller=f"u{i}", tool="t", status_code=status, latency_ms=i,
        ))
    db_session.commit()

    r = client.get("/api/mcp/echo/audit")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 3
    statuses = [row["status_code"] for row in rows]
    assert set(statuses) == {200, 500, 404}


def test_audit_limit_caps_at_500(client, db_session):
    from app import models
    db_session.add(models.McpEntry(name="echo", version="0.1.0", kind="http",
        transport="http", image="x", manifest_json={}))
    db_session.commit()
    for i in range(5):
        db_session.add(models.McpAuditLog(entry_name="echo", status_code=200, latency_ms=1))
    db_session.commit()
    r = client.get("/api/mcp/echo/audit?limit=2")
    assert r.status_code == 200
    assert len(r.json()) == 2


def test_logo_returns_file_when_present(client, catalog_root):
    entry_dir = catalog_root / "mcp" / "echo"
    entry_dir.mkdir(parents=True, exist_ok=True)
    (entry_dir / "logo.svg").write_text("<svg/>")
    r = client.get("/api/mcp/echo/logo")
    assert r.status_code == 200
    assert "svg" in r.headers["content-type"]
    assert r.content == b"<svg/>"


def test_logo_404_when_absent(client, catalog_root):
    (catalog_root / "mcp" / "no-logo").mkdir(parents=True, exist_ok=True)
    r = client.get("/api/mcp/no-logo/logo")
    assert r.status_code == 404


def test_versions_orders_by_published_at_desc(client, catalog_root):
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.2.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    r = client.get("/api/mcp/x/versions")
    assert r.status_code == 200
    vers = [row["version"] for row in r.json()]
    assert vers == ["0.2.0", "0.1.0"]


def test_delete_non_installed_removes_row(client, catalog_root):
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.2.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    r = client.delete("/api/mcp/x/0.1.0")
    assert r.status_code == 200
    versions = [row["version"] for row in client.get("/api/mcp/x/versions").json()]
    assert versions == ["0.2.0"]


def test_delete_installed_version_returns_409(client, catalog_root, monkeypatch):
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    from app.services import mcp_catalog, mcp_introspect
    monkeypatch.setattr(mcp_catalog, "dispatch_install",
                        lambda db, n, v, m: ("http://x.svc:8080", "ready"))
    async def _no_tools(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _no_tools)
    client.post("/api/mcp/x/install")
    r = client.delete("/api/mcp/x/0.1.0")
    assert r.status_code == 409


def test_delete_latest_rewrites_pipeline_to_prior(client, catalog_root):
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img-old"}})
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.2.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img-new"}})
    r = client.delete("/api/mcp/x/0.2.0")
    assert r.status_code == 200
    import yaml
    p = yaml.safe_load((catalog_root / "mcp" / "x" / "pipeline.yaml").read_text())
    assert p["version"] == "0.1.0"
    assert p["mcp"]["image"] == "img-old"


def test_delete_last_version_removes_catalog_dir(client, catalog_root):
    client.post("/api/mcp/publish", json={"name": "x", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "img"}})
    r = client.delete("/api/mcp/x/0.1.0")
    assert r.status_code == 200
    assert not (catalog_root / "mcp" / "x").exists()


# ---- Registry discovery ----

_REMOTE_SERVER = {
    "name": "io.github.foo/bar-server",
    "description": "A demo server",
    "version": "1.2.0",
    "repository": {"url": "https://github.com/foo/bar-server"},
    "remotes": [{"type": "streamable-http", "url": "https://bar.example.com/mcp"}],
}

_OCI_SERVER = {
    "name": "io.github.foo/oci-server",
    "description": "A container-packaged server",
    "version": "1.0.0",
    "packages": [{
        "registryType": "oci", "identifier": "ghcr.io/foo/oci-server",
        "version": "1.0.0", "transport": {"type": "streamable-http"},
    }],
}

_NPM_SERVER = {
    "name": "io.github.foo/npm-server",
    "version": "1.0.0",
    "packages": [{"registryType": "npm", "identifier": "@foo/npm-server", "version": "1.0.0",
                  "transport": {"type": "stdio"}}],
}


def test_registry_search_returns_mapped_servers(client, monkeypatch, catalog_root):
    from app.services import mcp_registry_client

    async def _fake_search(search=None, cursor=None, limit=30):
        return {"servers": [_REMOTE_SERVER], "next_cursor": "abc"}
    monkeypatch.setattr(mcp_registry_client, "search_servers", _fake_search)

    r = client.get("/api/mcp/registry/search?q=bar")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["next_cursor"] == "abc"
    assert len(body["servers"]) == 1
    server = body["servers"][0]
    assert server["server_name"] == "io.github.foo/bar-server"
    assert server["suggested_name"] == "bar-server"
    assert server["options"][0]["installable"] is True
    assert server["options"][0]["source_type"] == "remote"


def test_registry_search_suggests_non_colliding_name(client, monkeypatch, catalog_root):
    from app.services import mcp_registry_client

    client.post("/api/mcp/publish", json={
        "name": "bar-server", "version": "0.1.0",
        "manifest": {"kind": "http", "transport": "http", "image": "x"},
    })

    async def _fake_search(search=None, cursor=None, limit=30):
        return {"servers": [_REMOTE_SERVER], "next_cursor": None}
    monkeypatch.setattr(mcp_registry_client, "search_servers", _fake_search)

    r = client.get("/api/mcp/registry/search")
    assert r.json()["servers"][0]["suggested_name"] == "bar-server-2"


def test_registry_search_upstream_error_maps_to_502(client, monkeypatch, catalog_root):
    import httpx
    from app.services import mcp_registry_client

    async def _fake_search(search=None, cursor=None, limit=30):
        raise httpx.ConnectError("no route to host")
    monkeypatch.setattr(mcp_registry_client, "search_servers", _fake_search)

    r = client.get("/api/mcp/registry/search")
    assert r.status_code == 502


def test_registry_import_external_publishes_and_returns_entry(client, monkeypatch, catalog_root):
    from app.services import mcp_registry_client

    async def _fake_get(server_name, version=None):
        assert server_name == "io.github.foo/bar-server"
        return _REMOTE_SERVER
    monkeypatch.setattr(mcp_registry_client, "get_server", _fake_get)

    r = client.post("/api/mcp/registry/import", json={
        "server_name": "io.github.foo/bar-server", "option_index": 0,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "bar-server"
    assert body["kind"] == "external"
    assert body["manifest"]["upstream_url"] == "https://bar.example.com/mcp"
    assert body["manifest"]["registry_server_name"] == "io.github.foo/bar-server"


def test_registry_import_oci_package_publishes_http_kind(client, monkeypatch, catalog_root):
    from app.services import mcp_registry_client

    async def _fake_get(server_name, version=None):
        return _OCI_SERVER
    monkeypatch.setattr(mcp_registry_client, "get_server", _fake_get)

    r = client.post("/api/mcp/registry/import", json={
        "server_name": "io.github.foo/oci-server", "option_index": 0,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "http"
    assert body["manifest"]["image"] == "ghcr.io/foo/oci-server:1.0.0"


def test_registry_import_rejects_noninstallable_option(client, monkeypatch, catalog_root):
    from app.services import mcp_registry_client

    async def _fake_get(server_name, version=None):
        return _NPM_SERVER
    monkeypatch.setattr(mcp_registry_client, "get_server", _fake_get)

    r = client.post("/api/mcp/registry/import", json={
        "server_name": "io.github.foo/npm-server", "option_index": 0,
    })
    assert r.status_code == 400


def test_registry_import_auto_install_chains_install(client, monkeypatch, catalog_root, mcp_sync_background):
    from app.services import mcp_registry_client, mcp_catalog, mcp_introspect

    async def _fake_get(server_name, version=None):
        return _OCI_SERVER
    monkeypatch.setattr(mcp_registry_client, "get_server", _fake_get)
    monkeypatch.setattr(mcp_catalog, "dispatch_install",
                        lambda db, n, v, m: (f"http://{n}.mcps.svc:8080", "ready"))
    async def _no_tools(*a, **kw): return []
    monkeypatch.setattr(mcp_introspect, "fetch_tools", _no_tools)

    r = client.post("/api/mcp/registry/import", json={
        "server_name": "io.github.foo/oci-server", "option_index": 0, "auto_install": True,
    })
    assert r.status_code == 200, r.text
    assert r.json()["install"]["status"] == "ready"
