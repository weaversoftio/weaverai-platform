"""Skills marketplace: browse and import Agent Skills from public git repos.

There is no official Agent Skills registry API, so a "marketplace source" is
just a git repo containing skill directories. We fetch the repo's archive
tarball and scan it for SKILL.md files.

Tarball rather than a per-provider tree/blob API on purpose: GitHub's
unauthenticated REST is 60 req/hr and would need one call per skill, while a
skills repo is a few hundred KB of text. One request is faster, rate-limit-free,
and reuses the same hardened extraction path as uploads.

Everything is proxied through the backend (no CORS, no exposed URL, server-side
caching), mirroring mcp_registry_client.
"""
from __future__ import annotations

import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.services import skill_catalog
from app.services.ssrf_guard import UnsafeUpstreamUrlError, assert_public_http_url

logger = logging.getLogger(__name__)

MAX_REPO_TARBALL_BYTES = 25 * 1024 * 1024
MAX_SKILLS_PER_REPO = 500
_INDEX_TTL = 900   # 15 min
_ERROR_TTL = 60    # negative cache, so an offline UI doesn't re-stall on every poll
_PROBE_OK_TTL = 300
_PROBE_FAIL_TTL = 60

# Short connect timeout so a black-holed egress (the air-gapped case) fails fast
# instead of hanging a request for the axios client's 10-minute ceiling.
_TIMEOUT = httpx.Timeout(connect=3.0, read=20.0, write=10.0, pool=3.0)

PROVIDERS = {"github", "gitea", "generic"}

DEFAULT_SOURCE_REPOS: list[dict[str, Any]] = [
    {
        "name": "Anthropic Agent Skills",
        "repo_url": "https://github.com/anthropics/skills",
        "provider": "github",
        "ref": "main",
        "subdir": None,
    },
]

# key -> (stamped_at, ttl_seconds, value). Per-entry TTL because failures are
# cached far more briefly than successful indexes.
_cache: dict[str, tuple[float, float, Any]] = {}


class MarketplaceDisabledError(RuntimeError):
    """The marketplace is switched off for this deployment (air-gapped install)."""


class MarketplaceOfflineError(RuntimeError):
    """The source repo could not be reached — no egress, or the host is down."""


class MarketplaceError(RuntimeError):
    """The source repo responded, but not usefully (404, 5xx, malformed archive)."""


def _cache_get(key: str) -> Any:
    hit = _cache.get(key)
    if hit is None:
        return None
    stamped_at, ttl, value = hit
    if time.monotonic() - stamped_at > ttl:
        _cache.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: Any, ttl: float = _INDEX_TTL) -> None:
    _cache[key] = (time.monotonic(), ttl, value)


def clear_cache() -> None:
    _cache.clear()


# --- URL handling ---------------------------------------------------------

_GIT_SUFFIX_RE = re.compile(r"\.git$")


def _owner_repo(repo_url: str) -> tuple[str, str]:
    parsed = urlparse(repo_url)
    parts = [p for p in _GIT_SUFFIX_RE.sub("", parsed.path).strip("/").split("/") if p]
    if len(parts) < 2:
        raise ValueError(f"cannot derive owner/repo from {repo_url!r}")
    return parts[-2], parts[-1]


def _is_incluster_host(host: str) -> bool:
    host = (host or "").lower()
    return host.endswith(".svc") or host.endswith(".svc.cluster.local") or host == "localhost"


def assert_source_url_allowed(repo_url: str) -> None:
    """SSRF guard for a source repo, with a narrow opt-in for in-cluster git.

    The default guard rejects private addresses, which also blocks the platform's
    own Gitea. Rather than weakening it globally, SKILLS_SOURCE_ALLOW_PRIVATE
    exempts .svc hosts only.
    """
    parsed = urlparse(repo_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("repo_url must be http:// or https://")
    if not parsed.hostname:
        raise ValueError("repo_url must include a host")
    if settings.skills_source_allow_private and _is_incluster_host(parsed.hostname):
        return
    try:
        assert_public_http_url(repo_url)
    except UnsafeUpstreamUrlError as exc:
        raise ValueError(str(exc)) from exc


def tarball_urls(repo_url: str, provider: str, ref: str) -> list[str]:
    """Candidate archive URLs for a repo at `ref`, most likely first."""
    owner, repo = _owner_repo(repo_url)
    parsed = urlparse(repo_url)
    if provider == "github":
        return [
            f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/{ref}",
            # Fallback covers tags and raw commit SHAs, which have no refs/heads/ form.
            f"https://codeload.github.com/{owner}/{repo}/tar.gz/{ref}",
        ]
    # Gitea/Forgejo archive API; documented as the shape used for `generic` too.
    base = f"{parsed.scheme}://{parsed.netloc}"
    return [f"{base}/api/v1/repos/{owner}/{repo}/archive/{ref}.tar.gz"]


# --- Fetching -------------------------------------------------------------

def _require_enabled() -> None:
    if not settings.skills_marketplace_enabled:
        raise MarketplaceDisabledError(
            "the skills marketplace is disabled for this deployment; upload a .tar.gz instead"
        )


async def _download_tarball(urls: list[str], dest: Path) -> str:
    """Stream the first URL that works into `dest`. Returns the URL used."""
    last_error: Optional[Exception] = None
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True) as client:
        for url in urls:
            try:
                async with client.stream("GET", url) as resp:
                    if resp.status_code == 404:
                        last_error = MarketplaceError(f"{url} returned 404")
                        continue
                    if resp.status_code >= 400:
                        raise MarketplaceError(
                            f"source repo returned HTTP {resp.status_code}"
                        )
                    written = 0
                    with dest.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(256 * 1024):
                            written += len(chunk)
                            if written > MAX_REPO_TARBALL_BYTES:
                                raise MarketplaceError(
                                    f"source repo archive exceeds {MAX_REPO_TARBALL_BYTES} bytes"
                                )
                            fh.write(chunk)
                    return url
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
                raise MarketplaceOfflineError(
                    f"could not reach {urlparse(url).netloc}: {exc.__class__.__name__}"
                ) from exc
            except httpx.HTTPError as exc:
                last_error = MarketplaceError(str(exc))
    if isinstance(last_error, Exception):
        raise last_error
    raise MarketplaceError("no archive URL could be fetched")


def _scan_repo_tree(root: Path, subdir: Optional[str]) -> list[dict[str, Any]]:
    """Find every SKILL.md under `root` and describe the skill it belongs to.

    A skill whose frontmatter doesn't validate is reported as installable=False
    with a reason rather than dropped, so a broken upstream entry is visible
    instead of mysteriously absent.
    """
    # Archives always wrap everything in a single "<repo>-<sha>/" directory.
    children = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    base = children[0] if len(children) == 1 else root
    if subdir:
        candidate = base / subdir.strip("/")
        if not candidate.is_dir():
            raise MarketplaceError(f"subdir {subdir!r} not found in the repo")
        base = candidate

    out: list[dict[str, Any]] = []
    for md_path in sorted(base.rglob(skill_catalog.SKILL_MD)):
        rel = md_path.parent.relative_to(base).as_posix() or "."
        if len(md_path.parent.relative_to(base).parts) > 4:
            continue
        entry: dict[str, Any] = {
            "path": rel,
            "name": md_path.parent.name,
            "description": None,
            "version": None,
            "tags": [],
            "installable": False,
            "reason": None,
        }
        try:
            raw, _ = skill_catalog.parse_skill_md(
                md_path.read_text(encoding="utf-8", errors="replace")
            )
            fm = skill_catalog.validate_frontmatter(raw)
            entry.update(
                name=fm["name"],
                description=fm["description"],
                version=skill_catalog.coerce_version(fm),
                installable=True,
            )
        except (OSError, ValueError) as exc:
            entry["reason"] = str(exc)
        out.append(entry)
        if len(out) >= MAX_SKILLS_PER_REPO:
            logger.warning("repo index truncated at %d skills", MAX_SKILLS_PER_REPO)
            break
    return out


async def fetch_repo_index(repo: Any, *, refresh: bool = False) -> list[dict[str, Any]]:
    """List the importable skills in a source repo. Cached for _INDEX_TTL."""
    _require_enabled()
    assert_source_url_allowed(repo.repo_url)

    cache_key = f"index:{repo.repo_url}:{repo.ref}:{repo.subdir or ''}"
    if not refresh:
        cached = _cache_get(cache_key)
        if cached is not None:
            if isinstance(cached, Exception):
                raise cached
            return list(cached)

    urls = tarball_urls(repo.repo_url, repo.provider, repo.ref)
    try:
        with tempfile.TemporaryDirectory(prefix="weaverai-skills-repo-") as tmp:
            tmp_path = Path(tmp)
            archive = tmp_path / "repo.tar.gz"
            await _download_tarball(urls, archive)
            extracted = tmp_path / "x"
            skill_catalog.extract_bundle(archive, extracted, max_files=skill_catalog.MAX_REPO_INDEX_FILES)
            index = _scan_repo_tree(extracted, repo.subdir)
    except (MarketplaceOfflineError, MarketplaceError) as exc:
        _cache_set(cache_key, exc, ttl=_ERROR_TTL)
        raise
    except (skill_catalog.SkillCapError, ValueError) as exc:
        wrapped = MarketplaceError(str(exc))
        _cache_set(cache_key, wrapped, ttl=_ERROR_TTL)
        raise wrapped from exc

    _cache_set(cache_key, index)
    return index


async def stage_repo_skill(repo: Any, path: str) -> tuple[str, Any, dict[str, Any]]:
    """Download a repo and stage one skill directory from it for review.

    Returns (staging_token, BundleInfo, source-provenance dict).
    """
    _require_enabled()
    assert_source_url_allowed(repo.repo_url)
    if ".." in path.replace("\\", "/").split("/"):
        raise ValueError("invalid skill path")

    urls = tarball_urls(repo.repo_url, repo.provider, repo.ref)
    with tempfile.TemporaryDirectory(prefix="weaverai-skills-import-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "repo.tar.gz"
        await _download_tarball(urls, archive)
        extracted = tmp_path / "x"
        skill_catalog.extract_bundle(archive, extracted, max_files=skill_catalog.MAX_REPO_INDEX_FILES)

        children = [p for p in extracted.iterdir() if p.is_dir() and not p.name.startswith(".")]
        base = children[0] if len(children) == 1 else extracted
        if repo.subdir:
            base = base / repo.subdir.strip("/")
        src = base if path in ("", ".") else base / path
        if not (src / skill_catalog.SKILL_MD).is_file():
            raise MarketplaceError(f"no {skill_catalog.SKILL_MD} at {path!r} in the repo")

        token, info = skill_catalog.stage_from_directory(src)

    source = {
        "source_type": "marketplace",
        "source_repo_url": repo.repo_url,
        "source_ref": repo.ref,
        "source_path": path,
    }
    return token, info, source


# --- Status / air-gap detection ------------------------------------------

async def probe_online(repo_url: str = "https://codeload.github.com") -> bool:
    """Cheap reachability probe, cached so the UI can poll it freely."""
    cache_key = f"probe:{repo_url}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return bool(cached)
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True) as client:
            resp = await client.head(repo_url)
        online = resp.status_code < 500
    except httpx.HTTPError:
        online = False
    _cache_set(cache_key, online, ttl=_PROBE_OK_TTL if online else _PROBE_FAIL_TTL)
    return online


async def marketplace_status(db: Any) -> dict[str, Any]:
    """Everything the UI needs to decide between browse / offline / no-sources."""
    from app import models

    repos = db.query(models.SkillSourceRepo).order_by(models.SkillSourceRepo.id).all()
    enabled = bool(settings.skills_marketplace_enabled)
    online = False
    last_error = None
    if enabled and repos:
        probe_target = next(
            (r.repo_url for r in repos if r.enabled), repos[0].repo_url
        )
        parsed = urlparse(probe_target)
        online = await probe_online(f"{parsed.scheme}://{parsed.netloc}")
        if not online:
            last_error = f"{parsed.netloc} is unreachable from the platform"
    return {
        "enabled": enabled,
        "online": online,
        "sources_count": len(repos),
        "last_error": last_error,
    }


def seed_source_repos(db: Any) -> int:
    """Idempotently create the curated source repos. Returns how many were added."""
    from app import models

    created = 0
    for spec in DEFAULT_SOURCE_REPOS:
        exists = (
            db.query(models.SkillSourceRepo)
            .filter(models.SkillSourceRepo.repo_url == spec["repo_url"])
            .first()
        )
        if exists:
            continue
        db.add(
            models.SkillSourceRepo(
                name=spec["name"],
                repo_url=spec["repo_url"],
                provider=spec["provider"],
                ref=spec["ref"],
                subdir=spec.get("subdir"),
                enabled=True,
                curated=True,
                added_by="system",
            )
        )
        created += 1
    if created:
        db.commit()
        logger.info("skills: seeded %d curated marketplace source(s)", created)
    return created
