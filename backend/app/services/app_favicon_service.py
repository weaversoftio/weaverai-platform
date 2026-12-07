"""Use a running app's own favicon as its catalog card logo.

Apps without a catalog logo get a generated letters placeholder (component_service._generate_logo).
When the app has an HTTPRoute hostname, its own icon is fetched once and cached under
``<component>/logos/favicon.<ext>``; any failure leaves the placeholder in place.

The hostname is whatever the app's own route says, so nothing here is tied to a domain: it moves
with the platform. The fetch is bounded instead: https only, plain DNS names only (no IPs, ports
or paths), no redirects, short timeouts, a size cap, content sniffing, and SVGs with active
content are refused.
"""
import logging
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

MAX_BYTES = 200 * 1024
TIMEOUT_SECONDS = 3.0
DEADLINE_SECONDS = 8.0
MAX_ATTEMPTS = 5
MISS_TTL_SECONDS = 3600
REFRESH_AFTER_SECONDS = 7 * 24 * 3600

# host -> time.monotonic() until which a failed lookup is not retried (per worker process)
_misses: Dict[str, float] = {}

_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_PNG = b"\x89PNG\r\n\x1a\n"
_ICO = b"\x00\x00\x01\x00"
_ACTIVE_SVG = re.compile(rb"<script|<foreignobject|javascript:|\bon[a-z]+\s*=", re.IGNORECASE)
# Exactly what component_service._generate_logo writes.
_GENERATED_LOGO = re.compile(
    r'^<svg xmlns="http://www\.w3\.org/2000/svg" viewBox="0 0 100 100">\s*'
    r'<rect width="100" height="100" fill="#[0-9a-f]{6}" rx="8"/>\s*'
    r"<text [^>]*>[^<]{0,4}</text>\s*</svg>\s*$"
)
_MEDIA_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
_EXTENSIONS = tuple(_MEDIA_TYPES)


def is_valid_hostname(host: Optional[str]) -> bool:
    return host is not None and bool(_HOST_RE.match(host.lower()))


def media_type_for(suffix: str) -> str:
    return _MEDIA_TYPES.get(suffix.lower(), "application/octet-stream")


def is_generated_placeholder(content: bytes) -> bool:
    try:
        return bool(_GENERATED_LOGO.match(content.decode("utf-8")))
    except UnicodeDecodeError:
        return False


class _IconLinks(HTMLParser):
    """Collects <link rel="...icon..."> targets from a page, best first."""

    def __init__(self) -> None:
        super().__init__()
        self.links: List[Tuple[int, int, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = {k: (v or "") for k, v in attrs}
        href = a.get("href", "")
        if not href or "icon" not in a.get("rel", "").lower():
            return
        kind = a.get("type", "").lower()
        if kind == "image/svg+xml" or href.lower().endswith(".svg"):
            rank = 0
        elif kind == "image/png" or href.lower().endswith(".png"):
            rank = 1
        elif href.lower().endswith(".ico"):
            rank = 2
        else:
            rank = 3
        size = re.match(r"(\d+)x\d+", a.get("sizes", ""))
        self.links.append((rank, -(int(size.group(1)) if size else 0), href))


def _get(url: str, deadline: float, max_bytes: int = MAX_BYTES) -> Optional[bytes]:
    if time.monotonic() > deadline:
        return None
    try:
        with httpx.stream(
            "GET", url, timeout=TIMEOUT_SECONDS, follow_redirects=False, headers={"User-Agent": "weaverai-platform"}
        ) as resp:
            if resp.status_code != 200:
                return None
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    return None
            return body
    except Exception as exc:  # unreachable, TLS failure, DNS, timeout ...
        logger.debug("favicon fetch %s failed: %s", url, exc)
        return None


def _sniff(content: bytes) -> Optional[str]:
    """File extension for real image content, else None (e.g. an SPA's index.html)."""
    if content.startswith(_PNG):
        return ".png"
    if content.startswith(_ICO):
        return ".ico"
    head = content[:2048].lstrip().lower()
    if (head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head)) and not _ACTIVE_SVG.search(content):
        return ".svg"
    return None


def _candidates(hostname: str, deadline: float) -> List[str]:
    base = f"https://{hostname}/"
    urls: List[str] = []
    page = _get(base, deadline)
    if page:
        parser = _IconLinks()
        try:
            parser.feed(page.decode("utf-8", errors="replace"))
        except Exception:
            pass
        for _, _, href in sorted(parser.links):
            url = urljoin(base, href)
            parts = urlparse(url)
            if parts.scheme == "https" and parts.netloc.lower() == hostname:
                urls.append(url)
    for default in ("/favicon.svg", "/favicon.png", "/favicon.ico"):
        url = f"https://{hostname}{default}"
        if url not in urls:
            urls.append(url)
    return urls[:MAX_ATTEMPTS]


def _fetch(hostname: str) -> Optional[Tuple[bytes, str]]:
    deadline = time.monotonic() + DEADLINE_SECONDS
    for url in _candidates(hostname, deadline):
        body = _get(url, deadline)
        if not body:
            continue
        ext = _sniff(body)
        if ext:
            return body, ext
    return None


def _cached(logos_dir: Path) -> Optional[Path]:
    for ext in _EXTENSIONS:
        path = logos_dir / f"favicon{ext}"
        if path.is_file():
            return path
    return None


def _store(logos_dir: Path, content: bytes, ext: str) -> Path:
    logos_dir.mkdir(exist_ok=True)
    target = logos_dir / f"favicon{ext}"
    tmp = logos_dir / f".favicon{ext}.tmp"
    tmp.write_bytes(content)
    tmp.replace(target)
    for other in _EXTENSIONS:
        if other != ext:
            (logos_dir / f"favicon{other}").unlink(missing_ok=True)
    return target


def resolve_favicon(component_dir: Path, hostname: Optional[str]) -> Optional[Path]:
    """The app's cached favicon, fetching (or refreshing a week-old one) when needed.

    Returns None when there is no usable icon, so callers keep the letters placeholder.
    """
    logos_dir = component_dir / "logos"
    cached = _cached(logos_dir)
    if cached and time.time() - cached.stat().st_mtime < REFRESH_AFTER_SECONDS:
        return cached
    if hostname is None or not is_valid_hostname(hostname):
        return cached
    host = hostname.lower()
    if time.monotonic() < _misses.get(host, 0.0):
        return cached
    found = _fetch(host)
    if not found:
        _misses[host] = time.monotonic() + MISS_TTL_SECONDS
        return cached
    try:
        return _store(logos_dir, *found)
    except OSError:
        logger.warning("Could not store favicon for %s", host, exc_info=True)
        return cached
