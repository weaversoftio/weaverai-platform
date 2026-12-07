import os
import time
from contextlib import contextmanager

import pytest

from app.services import app_favicon_service as svc
from app.services.component_service import _generate_logo

HOST = "acmeops.platform.example.com"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
ICO = b"\x00\x00\x01\x00" + b"0" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle r="4"/></svg>'

PAGE = (
    b'<html><head><link rel="icon" type="image/x-icon" href="/favicon.ico" sizes="any" />'
    b'<link rel="icon" type="image/svg+xml" href="/favicon.svg" />'
    b'<link rel="icon" type="image/png" sizes="256x256" href="/favicon-256.png" /></head></html>'
)


class _Resp:
    def __init__(self, status, body, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def iter_bytes(self):
        for i in range(0, len(self._body), 1024):
            yield self._body[i : i + 1024]


@pytest.fixture
def web(monkeypatch):
    """Fake HTTP: web.routes maps url -> (status, body); web.calls records every request."""

    class Web:
        routes: dict = {}
        calls: list = []

    w = Web()
    w.routes, w.calls = {}, []

    @contextmanager
    def fake_stream(method, url, **kw):
        w.calls.append(url)
        status, body = w.routes.get(url, (404, b""))
        yield _Resp(status, body)

    monkeypatch.setattr(svc.httpx, "stream", fake_stream)
    svc._misses.clear()
    return w


@pytest.fixture
def comp(tmp_path):
    return tmp_path


def _url(path):
    return f"https://{HOST}{path}"


# --- hostname validation -----------------------------------------------------------------


@pytest.mark.parametrize("host", [HOST, "a.b.co", "my-app.example.org"])
def test_plain_dns_names_are_accepted(host):
    assert svc.is_valid_hostname(host)


@pytest.mark.parametrize(
    "host", ["", "localhost", "10.0.0.1", "192.0.2.12", "host:8080", "a.com/path", "a.com?x=1", "-bad.example.com", None]
)
def test_ips_ports_paths_and_junk_are_rejected(host):
    assert not svc.is_valid_hostname(host)


# --- fetching ----------------------------------------------------------------------------


def test_prefers_svg_from_the_page_links_and_caches_it_in_logos(web, comp):
    web.routes[_url("/")] = (200, PAGE)
    web.routes[_url("/favicon.svg")] = (200, SVG)
    web.routes[_url("/favicon.ico")] = (200, ICO)

    path = svc.resolve_favicon(comp, HOST)

    assert path == comp / "logos" / "favicon.svg"
    assert path.read_bytes() == SVG


def test_falls_back_to_default_paths_when_the_page_has_no_links(web, comp):
    web.routes[_url("/")] = (200, b"<html></html>")
    web.routes[_url("/favicon.ico")] = (200, ICO)

    assert svc.resolve_favicon(comp, HOST) == comp / "logos" / "favicon.ico"


def test_html_served_in_place_of_an_image_is_rejected(web, comp):
    """SPAs answer unknown paths (like /logo.svg) with their index.html."""
    web.routes[_url("/")] = (200, PAGE)
    web.routes[_url("/favicon.svg")] = (200, b"<!doctype html><html><body>app</body></html>")

    assert svc.resolve_favicon(comp, HOST) is None


@pytest.mark.parametrize(
    "bad",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:x()"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject/></svg>',
    ],
)
def test_svg_with_active_content_is_rejected(web, comp, bad):
    web.routes[_url("/")] = (200, b"<html></html>")
    web.routes[_url("/favicon.svg")] = (200, bad)

    assert svc.resolve_favicon(comp, HOST) is None


def test_icon_links_to_other_hosts_are_ignored(web, comp):
    web.routes[_url("/")] = (200, b'<link rel="icon" href="https://evil.example.net/i.svg">')
    web.routes["https://evil.example.net/i.svg"] = (200, SVG)

    assert svc.resolve_favicon(comp, HOST) is None
    assert "https://evil.example.net/i.svg" not in web.calls


def test_oversized_icons_are_rejected(web, comp):
    web.routes[_url("/")] = (200, b"<html></html>")
    web.routes[_url("/favicon.ico")] = (200, ICO + b"0" * svc.MAX_BYTES)

    assert svc.resolve_favicon(comp, HOST) is None


def test_redirects_count_as_a_miss(web, comp):
    web.routes[_url("/")] = (302, b"")
    web.routes[_url("/favicon.svg")] = (302, b"")
    web.routes[_url("/favicon.ico")] = (302, b"")

    assert svc.resolve_favicon(comp, HOST) is None


def test_invalid_hostname_makes_no_requests(web, comp):
    assert svc.resolve_favicon(comp, "10.0.0.1") is None
    assert svc.resolve_favicon(comp, None) is None
    assert web.calls == []


def test_network_errors_are_a_quiet_miss(monkeypatch, comp):
    @contextmanager
    def boom(*a, **kw):
        raise OSError("unreachable")
        yield

    monkeypatch.setattr(svc.httpx, "stream", boom)
    svc._misses.clear()

    assert svc.resolve_favicon(comp, HOST) is None


# --- caching -----------------------------------------------------------------------------


def test_a_miss_is_remembered_so_dead_apps_are_not_retried(web, comp):
    assert svc.resolve_favicon(comp, HOST) is None
    first = len(web.calls)
    assert first > 0

    assert svc.resolve_favicon(comp, HOST) is None
    assert len(web.calls) == first


def test_a_fresh_cached_icon_is_served_without_any_request(web, comp):
    (comp / "logos").mkdir()
    cached = comp / "logos" / "favicon.png"
    cached.write_bytes(PNG)

    assert svc.resolve_favicon(comp, HOST) == cached
    assert web.calls == []


def test_a_stale_icon_is_refreshed(web, comp):
    (comp / "logos").mkdir()
    old = comp / "logos" / "favicon.png"
    old.write_bytes(PNG)
    week_ago = time.time() - svc.REFRESH_AFTER_SECONDS - 60
    os.utime(old, (week_ago, week_ago))
    web.routes[_url("/")] = (200, b"<html></html>")
    web.routes[_url("/favicon.svg")] = (200, SVG)

    path = svc.resolve_favicon(comp, HOST)

    assert path == comp / "logos" / "favicon.svg"
    assert not old.exists()


def test_a_stale_icon_is_kept_when_the_refresh_fails(web, comp):
    (comp / "logos").mkdir()
    old = comp / "logos" / "favicon.png"
    old.write_bytes(PNG)
    week_ago = time.time() - svc.REFRESH_AFTER_SECONDS - 60
    os.utime(old, (week_ago, week_ago))

    assert svc.resolve_favicon(comp, HOST) == old


# --- placeholder detection ---------------------------------------------------------------


def test_the_generated_letter_logo_is_recognised_as_a_placeholder(comp):
    _generate_logo("control-ops", comp)

    assert svc.is_generated_placeholder((comp / "logos" / "logo.svg").read_bytes())


def test_a_real_logo_is_not_a_placeholder():
    assert not svc.is_generated_placeholder(SVG)
    assert not svc.is_generated_placeholder(PNG)


def test_media_types():
    assert svc.media_type_for(".svg") == "image/svg+xml"
    assert svc.media_type_for(".png") == "image/png"
    assert svc.media_type_for(".ico") == "image/x-icon"


# --- logo endpoint integration -----------------------------------------------------------


@pytest.fixture
def logo_env(web, comp, monkeypatch):
    from app.api import component_helpers

    monkeypatch.setattr(component_helpers.component_service, "resolve_component_dir", lambda name, t: comp)
    monkeypatch.setattr(component_helpers, "_route_hostname", lambda db, name: HOST)
    _generate_logo("acmeops", comp)
    return component_helpers


def _logo(helper, db=object()):
    return helper.get_component_logo_helper(
        name="acmeops", component_type="common-bs", get_info_func=lambda n: {"logo": "logos/logo.svg"}, db=db
    )


def test_placeholder_logo_is_replaced_by_the_apps_own_favicon(logo_env, web):
    web.routes[_url("/")] = (200, PAGE)
    web.routes[_url("/favicon.svg")] = (200, SVG)

    resp = _logo(logo_env)

    assert resp.body == SVG
    assert resp.media_type == "image/svg+xml"
    assert "sandbox" in resp.headers["content-security-policy"]


def test_placeholder_is_kept_when_the_app_has_no_icon(logo_env, web, comp):
    resp = _logo(logo_env)

    assert resp.body == (comp / "logos" / "logo.svg").read_bytes()


def test_a_real_logo_is_never_replaced_or_fetched(logo_env, web, comp):
    (comp / "logos" / "logo.svg").write_bytes(SVG)
    web.routes[_url("/")] = (200, PAGE)

    resp = _logo(logo_env)

    assert resp.body == SVG
    assert web.calls == []


def test_without_a_db_the_behaviour_is_unchanged(logo_env, web, comp):
    """databases/mcp call the helper without db: they must keep serving the file as before."""
    resp = _logo(logo_env, db=None)

    assert resp.body == (comp / "logos" / "logo.svg").read_bytes()
    assert web.calls == []


# --- the routes must pass the db so the favicon step can run -----------------------------


@pytest.mark.parametrize(
    "module,func",
    [("app.api.components", "get_component_logo"), ("app.api.common_bs_components", "get_common_bs_component_logo")],
)
def test_logo_routes_pass_the_db_to_the_helper(monkeypatch, module, func):
    """The V2 cards call /api/components/<name>/logo; both routes must enable the favicon step."""
    import importlib

    mod = importlib.import_module(module)
    seen = {}
    monkeypatch.setattr(mod, "get_component_logo_helper", lambda **kw: seen.update(kw) or "ok")
    sentinel = object()

    assert getattr(mod, func)("acmeops", db=sentinel) == "ok"
    assert seen["db"] is sentinel
