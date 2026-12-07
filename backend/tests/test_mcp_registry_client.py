import pytest
import respx
import httpx
from app.services import mcp_registry_client as reg


@pytest.fixture(autouse=True)
def _clear_registry_cache():
    reg._cache.clear()
    yield
    reg._cache.clear()


@pytest.fixture(autouse=True)
def _registry_base_url(monkeypatch):
    # search_servers/get_server build their client from MCP_REGISTRY_BASE_URL — point
    # it at the respx-mocked host each test uses instead of the real public registry.
    monkeypatch.setenv("MCP_REGISTRY_BASE_URL", "https://registry.test")


_REMOTE_LIST_RESPONSE = {
    "servers": [
        {
            "server": {"name": "a/b", "version": "1.0.0", "remotes": [
                {"type": "streamable-http", "url": "https://a.test/mcp"}]},
            "_meta": {"io.modelcontextprotocol.registry/official": {"isLatest": False}},
        },
        {
            "server": {"name": "a/b", "version": "1.1.0", "remotes": [
                {"type": "streamable-http", "url": "https://a.test/mcp"}]},
            "_meta": {"io.modelcontextprotocol.registry/official": {"isLatest": True}},
        },
    ],
    "metadata": {"nextCursor": "a/b:1.1.0", "count": 2},
}


@pytest.mark.asyncio
async def test_search_servers_unwraps_and_filters_to_latest():
    with respx.mock(base_url="https://registry.test") as r:
        r.get("/v0.1/servers").mock(return_value=httpx.Response(200, json=_REMOTE_LIST_RESPONSE))
        result = await reg.search_servers(search="b")

    assert [s["version"] for s in result["servers"]] == ["1.1.0"]
    assert result["next_cursor"] == "a/b:1.1.0"


@pytest.mark.asyncio
async def test_search_servers_caches_identical_query():
    call_count = 0
    with respx.mock(base_url="https://registry.test") as r:
        def _responder(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(200, json=_REMOTE_LIST_RESPONSE)
        r.get("/v0.1/servers").mock(side_effect=_responder)

        await reg.search_servers(search="b")
        await reg.search_servers(search="b")

    assert call_count == 1


@pytest.mark.asyncio
async def test_get_server_with_version_hits_versions_endpoint():
    with respx.mock(base_url="https://registry.test") as r:
        r.get("/v0.1/servers/a%2Fb/versions/1.0.0").mock(
            return_value=httpx.Response(200, json={"server": {"name": "a/b", "version": "1.0.0"}}))
        server = await reg.get_server("a/b", version="1.0.0")

    assert server["version"] == "1.0.0"


@pytest.mark.asyncio
async def test_get_server_without_version_picks_latest():
    with respx.mock(base_url="https://registry.test") as r:
        r.get("/v0.1/servers/a%2Fb/versions").mock(return_value=httpx.Response(200, json=_REMOTE_LIST_RESPONSE))
        server = await reg.get_server("a/b")

    assert server["version"] == "1.1.0"


@pytest.mark.asyncio
async def test_get_server_no_versions_raises():
    with respx.mock(base_url="https://registry.test") as r:
        r.get("/v0.1/servers/missing%2Fserver/versions").mock(
            return_value=httpx.Response(200, json={"servers": [], "metadata": {}}))
        with pytest.raises(ValueError):
            await reg.get_server("missing/server")


def test_map_remote_streamable_http_is_installable_external():
    options = reg.map_server_to_install_options({
        "remotes": [{"type": "streamable-http", "url": "https://x.test/mcp"}],
    })
    assert options[0]["installable"] is True
    assert options[0]["publish_kind"] == "external"
    assert options[0]["transport"] == "http"
    assert options[0]["publish_payload"]["upstream_url"] == "https://x.test/mcp"


def test_map_remote_unknown_transport_not_installable():
    options = reg.map_server_to_install_options({"remotes": [{"type": "websocket", "url": "https://x.test"}]})
    assert options[0]["installable"] is False
    assert "unsupported" in options[0]["reason"]


def test_map_oci_package_non_stdio_is_installable_http():
    options = reg.map_server_to_install_options({"packages": [{
        "registryType": "oci", "identifier": "ghcr.io/x/y", "version": "2.0.0",
        "transport": {"type": "streamable-http"},
    }]})
    assert options[0]["installable"] is True
    assert options[0]["publish_kind"] == "http"
    assert options[0]["publish_payload"]["manifest"]["image"] == "ghcr.io/x/y:2.0.0"
    assert options[0]["publish_payload"]["manifest"]["transport"] == "http"


def test_map_oci_package_stdio_not_installable():
    options = reg.map_server_to_install_options({"packages": [{
        "registryType": "oci", "identifier": "ghcr.io/x/y", "transport": {"type": "stdio"},
    }]})
    assert options[0]["installable"] is False
    assert "stdio" in options[0]["reason"]


@pytest.mark.parametrize("registry_type", ["npm", "pypi", "nuget", "mcpb"])
def test_map_build_required_packages_not_installable(registry_type):
    options = reg.map_server_to_install_options({"packages": [{
        "registryType": registry_type, "identifier": "x", "transport": {"type": "stdio"},
    }]})
    assert options[0]["installable"] is False
    assert options[0]["publish_kind"] is None


def test_derive_entry_name_slugifies_reverse_dns():
    assert reg.derive_entry_name("io.github.foo/Bar_Baz") == "bar-baz"


def test_derive_entry_name_numeric_tail_gets_prefixed():
    assert reg.derive_entry_name("io.github.foo/123") == "mcp-123"


def test_derive_entry_name_empty_falls_back():
    assert reg.derive_entry_name("") == "mcp-server"


def test_unique_entry_name_dedups_on_collision():
    existing = {"bar", "bar-2"}
    assert reg.unique_entry_name("bar", existing) == "bar-3"
    assert reg.unique_entry_name("baz", existing) == "baz"


def test_coerce_version_passes_through_valid_semver():
    assert reg.coerce_version("2.3.4") == "2.3.4"


def test_coerce_version_falls_back_on_invalid():
    assert reg.coerce_version("v1") == "0.1.0"
    assert reg.coerce_version(None) == "0.1.0"
