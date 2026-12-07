"""Guard against SSRF via user-supplied upstream URLs (e.g. external MCP entries).

Rejects anything that isn't a plain public http(s) host: private/loopback/link-local
(covers the 169.254.169.254 cloud metadata endpoint)/reserved/multicast ranges.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeUpstreamUrlError(ValueError):
    pass


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def assert_public_http_url(url: str) -> None:
    """Raise UnsafeUpstreamUrlError unless `url` is http(s) and, when its host resolves,
    resolves only to public IP addresses. Call both when an upstream_url is registered
    and again right before each proxied request (DNS can change between the two).

    A host that fails to resolve at all is let through rather than rejected: the real
    proxied request would fail identically (same execution context, so no SSRF is
    actually reachable), and rejecting here would also block hosts that are legitimately
    unresolvable outside the cluster's own DNS but resolve fine (and get caught below)
    once this check runs from the backend pod itself.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeUpstreamUrlError("upstream_url must be http:// or https://")
    hostname = parsed.hostname
    if not hostname:
        raise UnsafeUpstreamUrlError("upstream_url must include a host")

    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return

    for info in infos:
        addr = info[4][0]
        ip = ipaddress.ip_address(addr.split("%", 1)[0])  # strip IPv6 zone id if present
        if not _is_public_ip(ip):
            raise UnsafeUpstreamUrlError(
                f"upstream_url host '{hostname}' resolves to a non-public address ({addr}); "
                "external MCP entries cannot target private/internal networks"
            )
