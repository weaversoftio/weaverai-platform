"""Client for the official MCP Registry (browse/discover public MCP servers).

Proxied entirely through the backend so the frontend never talks to the external
registry directly (no CORS, no exposed URL, server-side caching).
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Optional
from urllib.parse import quote

import httpx

from app.services.mcp_catalog import SEMVER_RE

_OFFICIAL_META_KEY = "io.modelcontextprotocol.registry/official"

DEFAULT_BASE_URL = "https://registry.modelcontextprotocol.io"
_CACHE_TTL_SECONDS = 300

# kind=stdio has no stdio->HTTP bridge in Installation/core/mcp-server-chart (only a TCP
# readiness probe), so an oci package whose own transport is stdio can't actually run there.
_INSTALLABLE_PACKAGE_REGISTRY_TYPES = {"oci"}
_REMOTE_TRANSPORT_MAP = {"streamable-http": "http", "sse": "sse"}

_cache: dict[str, tuple[float, Any]] = {}


def _base_url() -> str:
    return (os.environ.get("MCP_REGISTRY_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _cache_get(key: str) -> Any:
    hit = _cache.get(key)
    if not hit:
        return None
    stamped_at, value = hit
    if time.monotonic() - stamped_at > _CACHE_TTL_SECONDS:
        _cache.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: Any) -> None:
    _cache[key] = (time.monotonic(), value)


def _is_latest(wrapped: dict) -> bool:
    """Registry list/version-list items wrap {"server": {...}, "_meta": {...}}."""
    flag = (wrapped.get("_meta") or {}).get(_OFFICIAL_META_KEY, {}).get("isLatest")
    return flag is not False  # default to keeping it if the flag is absent


async def search_servers(search: Optional[str] = None, cursor: Optional[str] = None, limit: int = 30) -> dict:
    """GET /v0.1/servers — cursor-based pagination, optional substring `search`.

    Registry list responses can include multiple versions of the same server as
    separate rows; this collapses to latest-only (per the registry's own isLatest
    flag) since a browse-and-install list should show one card per server.
    Returns {"servers": [<unwrapped server dict>, ...], "next_cursor": str|None}.
    """
    cache_key = f"search:{search or ''}:{cursor or ''}:{limit}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params: dict[str, Any] = {"limit": limit}
    if search:
        params["search"] = search
    if cursor:
        params["cursor"] = cursor

    async with httpx.AsyncClient(base_url=_base_url(), timeout=10.0) as client:
        resp = await client.get("/v0.1/servers", params=params)
        resp.raise_for_status()
        raw = resp.json()

    result = {
        "servers": [w["server"] for w in raw.get("servers", []) if _is_latest(w) and "server" in w],
        "next_cursor": (raw.get("metadata") or {}).get("nextCursor"),
    }
    _cache_set(cache_key, result)
    return result


async def get_server(server_name: str, version: Optional[str] = None) -> dict:
    """Fetch one server's detail (unwrapped). There is no bare /v0.1/servers/{name} endpoint —
    a specific version comes from /versions/{version}; the latest is picked out of /versions."""
    cache_key = f"server:{server_name}:{version or ''}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    encoded = quote(server_name, safe="")
    async with httpx.AsyncClient(base_url=_base_url(), timeout=10.0) as client:
        if version:
            resp = await client.get(f"/v0.1/servers/{encoded}/versions/{quote(version, safe='')}")
            resp.raise_for_status()
            data = resp.json()["server"]
        else:
            resp = await client.get(f"/v0.1/servers/{encoded}/versions")
            resp.raise_for_status()
            wrapped_versions = resp.json().get("servers", [])
            if not wrapped_versions:
                raise ValueError(f"no versions found for server {server_name!r}")
            latest = next((w for w in wrapped_versions if _is_latest(w)), wrapped_versions[0])
            data = latest["server"]

    _cache_set(cache_key, data)
    return data


def map_server_to_install_options(server: dict) -> list[dict[str, Any]]:
    """Turn a registry server's remotes[]/packages[] into normalized install options.

    Each option: {source_type, transport, installable, reason, publish_payload}.
    `publish_payload` is exactly what /publish or /publish-external expects as `manifest`
    (plus name/version, filled in by the caller) — this is the single source of truth for
    eligibility so the search/detail endpoints and the import endpoint agree.
    """
    options: list[dict[str, Any]] = []

    for remote in server.get("remotes") or []:
        remote_type = remote.get("type")
        transport = _REMOTE_TRANSPORT_MAP.get(remote_type)
        options.append({
            "source_type": "remote",
            "transport": transport or remote_type,
            "installable": transport is not None and bool(remote.get("url")),
            "reason": None if transport else f"unsupported remote transport: {remote_type}",
            "publish_kind": "external",
            "publish_payload": {
                "upstream_url": remote.get("url"),
                "manifest": {"transport": transport or "sse"},
            },
        })

    for pkg in server.get("packages") or []:
        registry_type = pkg.get("registryType")
        pkg_transport = (pkg.get("transport") or {}).get("type")

        if registry_type not in _INSTALLABLE_PACKAGE_REGISTRY_TYPES:
            options.append({
                "source_type": f"package:{registry_type}",
                "transport": pkg_transport,
                "installable": False,
                "reason": f"{registry_type} packages require a build step, not supported yet",
                "publish_kind": None,
                "publish_payload": None,
            })
            continue

        if pkg_transport == "stdio":
            options.append({
                "source_type": "package:oci",
                "transport": "stdio",
                "installable": False,
                "reason": "stdio transport has no HTTP bridge in the platform's MCP chart",
                "publish_kind": None,
                "publish_payload": None,
            })
            continue

        transport = _REMOTE_TRANSPORT_MAP.get(pkg_transport or "", "http")
        identifier = pkg.get("identifier") or ""
        version = pkg.get("version")
        base = (pkg.get("registryBaseUrl") or "").rstrip("/")
        image = f"{base}/{identifier}" if base else identifier
        if version and not image.endswith(f":{version}"):
            image = f"{image}:{version}"
        options.append({
            "source_type": "package:oci",
            "transport": transport,
            "installable": bool(identifier),
            "reason": None if identifier else "package missing identifier",
            "publish_kind": "http",
            "publish_payload": {
                "manifest": {"kind": "http", "transport": transport, "image": image},
            },
        })

    return options


_SLUG_RE = re.compile(r"[^a-z0-9-]+")


def derive_entry_name(registry_name: str) -> str:
    """Reverse-DNS registry name (e.g. "io.github.foo/bar-baz") -> local NAME_RE-safe slug."""
    tail = (registry_name or "").rstrip("/").rsplit("/", 1)[-1]
    slug = _SLUG_RE.sub("-", tail.lower()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"mcp-{slug}" if slug else "mcp-server"
    return slug[:63].rstrip("-") or "mcp-server"


def unique_entry_name(base_name: str, existing_names: set[str]) -> str:
    """Append -2, -3, ... until the name doesn't collide with `existing_names`."""
    if base_name not in existing_names:
        return base_name
    n = 2
    while True:
        candidate = f"{base_name}-{n}"[:63]
        if candidate not in existing_names:
            return candidate
        n += 1


_FALLBACK_VERSION = "0.1.0"


def coerce_version(version: Optional[str]) -> str:
    """Pass through valid semver, else fall back to a safe default."""
    if version and SEMVER_RE.match(version):
        return version
    return _FALLBACK_VERSION


__all__ = [
    "search_servers",
    "get_server",
    "map_server_to_install_options",
    "derive_entry_name",
    "unique_entry_name",
    "coerce_version",
]
