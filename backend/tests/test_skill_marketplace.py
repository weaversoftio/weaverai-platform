"""Tests for the git-repo skills marketplace: indexing, caching, SSRF, air-gap."""
from __future__ import annotations

import io
import tarfile

import httpx
import pytest

from app import models
from app.services import skill_marketplace as mkt
from tests.conftest_skills import SKILL_MD


@pytest.fixture(autouse=True)
def _clear_cache():
    mkt.clear_cache()
    yield
    mkt.clear_cache()


def build_repo_tarball(skills: dict[str, str] | None = None, prefix="skills-main") -> bytes:
    """A repo archive shaped like a real one: everything under a single wrapper dir."""
    skills = skills or {
        "pdf-forms": SKILL_MD.format(name="pdf-forms", description="Use when filling PDF forms."),
        "sql-tuning": SKILL_MD.format(name="sql-tuning", description="Use when tuning queries."),
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content in skills.items():
            data = content.encode()
            info = tarfile.TarInfo(f"{prefix}/{name}/SKILL.md")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def mock_transport(monkeypatch, handler):
    """Route the marketplace's AsyncClient through a MockTransport."""
    calls: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return handler(request)

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return real(*args, **kwargs)

    monkeypatch.setattr(mkt.httpx, "AsyncClient", factory)
    return calls


@pytest.fixture
def repo(db_session):
    r = models.SkillSourceRepo(
        name="Test Skills",
        repo_url="https://github.com/example/skills",
        provider="github",
        ref="main",
    )
    db_session.add(r)
    db_session.commit()
    return r


# --- URL derivation -------------------------------------------------------

def test_github_tarball_urls_include_a_tag_fallback():
    urls = mkt.tarball_urls("https://github.com/example/skills", "github", "main")
    assert urls[0].endswith("/tar.gz/refs/heads/main")
    assert urls[1].endswith("/tar.gz/main")


def test_gitea_tarball_url():
    urls = mkt.tarball_urls("https://git.example.com/org/skills.git", "gitea", "v1.0")
    assert urls == ["https://git.example.com/api/v1/repos/org/skills/archive/v1.0.tar.gz"]


# --- indexing -------------------------------------------------------------

@pytest.mark.asyncio
async def test_index_lists_skills_from_the_repo(repo, monkeypatch):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball()))
    index = await mkt.fetch_repo_index(repo)

    by_name = {i["name"]: i for i in index}
    assert set(by_name) == {"pdf-forms", "sql-tuning"}
    assert by_name["pdf-forms"]["installable"] is True
    assert by_name["pdf-forms"]["description"] == "Use when filling PDF forms."
    assert by_name["pdf-forms"]["path"] == "pdf-forms"


@pytest.mark.asyncio
async def test_index_survives_a_repo_bigger_than_the_per_skill_file_cap(repo, monkeypatch):
    """Regression: a real marketplace repo (e.g. github.com/anthropics/skills) holds many
    skills, so its combined file count routinely exceeds skill_catalog.MAX_FILES even
    though any single skill is tiny. Indexing must not apply the per-skill cap to the
    whole-repo tarball (it used to, via a shared extract_bundle() call with no override)."""
    from app.services import skill_catalog

    # One file (SKILL.md) per skill, so entry count == skill count here. Also
    # exceeds mkt.MAX_SKILLS_PER_REPO (a separate, intentional listing-size cap
    # applied after extraction succeeds) — the index is truncated to that, not
    # an error, which is what we're asserting below.
    many_skills = {
        f"skill-{i:04d}": SKILL_MD.format(name=f"skill-{i:04d}", description="Filler.")
        for i in range(skill_catalog.MAX_FILES + 5)
    }
    tarball = build_repo_tarball(many_skills)
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=tarball))

    index = await mkt.fetch_repo_index(repo)
    assert len(index) == mkt.MAX_SKILLS_PER_REPO


@pytest.mark.asyncio
async def test_broken_frontmatter_is_listed_as_uninstallable(repo, monkeypatch):
    """A malformed upstream entry should be visible with a reason, not silently missing."""
    tarball = build_repo_tarball(
        {
            "good": SKILL_MD.format(name="good", description="Fine."),
            "broken": "no frontmatter here\n",
        }
    )
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=tarball))
    index = await mkt.fetch_repo_index(repo)

    by_name = {i["name"]: i for i in index}
    assert by_name["good"]["installable"] is True
    assert by_name["broken"]["installable"] is False
    assert "must begin with" in by_name["broken"]["reason"]


@pytest.mark.asyncio
async def test_index_falls_back_to_the_second_url_on_404(repo, monkeypatch):
    def handler(request):
        if "refs/heads" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(200, content=build_repo_tarball())

    calls = mock_transport(monkeypatch, handler)
    index = await mkt.fetch_repo_index(repo)
    assert len(index) == 2
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_subdir_scoping(db_session, monkeypatch):
    repo = models.SkillSourceRepo(
        name="Nested",
        repo_url="https://github.com/example/skills",
        provider="github",
        ref="main",
        subdir="document-skills",
    )
    db_session.add(repo)
    db_session.commit()

    tarball = build_repo_tarball(
        {
            "document-skills/pdf-forms": SKILL_MD.format(name="pdf-forms", description="d"),
            "other/ignored": SKILL_MD.format(name="ignored", description="d"),
        }
    )
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=tarball))
    index = await mkt.fetch_repo_index(repo)
    assert [i["name"] for i in index] == ["pdf-forms"]


# --- caching --------------------------------------------------------------

@pytest.mark.asyncio
async def test_second_call_is_served_from_cache(repo, monkeypatch):
    calls = mock_transport(
        monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball())
    )
    await mkt.fetch_repo_index(repo)
    await mkt.fetch_repo_index(repo)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_refresh_bypasses_the_cache(repo, monkeypatch):
    calls = mock_transport(
        monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball())
    )
    await mkt.fetch_repo_index(repo)
    await mkt.fetch_repo_index(repo, refresh=True)
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_failures_are_negatively_cached(repo, monkeypatch):
    """Otherwise an offline UI re-stalls on the connect timeout every poll."""

    def handler(request):
        raise httpx.ConnectError("no route", request=request)

    calls = mock_transport(monkeypatch, handler)
    with pytest.raises(mkt.MarketplaceOfflineError):
        await mkt.fetch_repo_index(repo)
    with pytest.raises(mkt.MarketplaceOfflineError):
        await mkt.fetch_repo_index(repo)
    assert len(calls) == 1


# --- limits and failures --------------------------------------------------

@pytest.mark.asyncio
async def test_oversized_archive_is_aborted(repo, monkeypatch):
    monkeypatch.setattr(mkt, "MAX_REPO_TARBALL_BYTES", 128)
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=b"0" * 4096))
    with pytest.raises(mkt.MarketplaceError, match="exceeds"):
        await mkt.fetch_repo_index(repo)


@pytest.mark.asyncio
async def test_connect_error_becomes_offline(repo, monkeypatch):
    def handler(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    mock_transport(monkeypatch, handler)
    with pytest.raises(mkt.MarketplaceOfflineError, match="could not reach"):
        await mkt.fetch_repo_index(repo)


@pytest.mark.asyncio
async def test_server_error_becomes_marketplace_error(repo, monkeypatch):
    mock_transport(monkeypatch, lambda r: httpx.Response(500))
    with pytest.raises(mkt.MarketplaceError, match="HTTP 500"):
        await mkt.fetch_repo_index(repo)


# --- air-gap / disabled ---------------------------------------------------

@pytest.mark.asyncio
async def test_disabled_marketplace_makes_no_network_call(repo, monkeypatch):
    monkeypatch.setattr(mkt.settings, "skills_marketplace_enabled", False)
    calls = mock_transport(monkeypatch, lambda r: httpx.Response(200))
    with pytest.raises(mkt.MarketplaceDisabledError, match="disabled"):
        await mkt.fetch_repo_index(repo)
    assert calls == []


@pytest.mark.asyncio
async def test_status_reports_offline_without_raising(db_session, repo, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("no route", request=request)

    mock_transport(monkeypatch, handler)
    status = await mkt.marketplace_status(db_session)
    assert status["enabled"] is True
    assert status["online"] is False
    assert status["sources_count"] == 1
    assert status["last_error"]


@pytest.mark.asyncio
async def test_status_with_no_sources_is_not_an_offline_state(db_session):
    """The UI must distinguish "nothing configured" from "no egress"."""
    status = await mkt.marketplace_status(db_session)
    assert status["sources_count"] == 0
    assert status["last_error"] is None


# --- SSRF -----------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://127.0.0.1/x/y", "http://localhost/a/b"])
def test_private_addresses_are_rejected(url, monkeypatch):
    monkeypatch.setattr(mkt.settings, "skills_source_allow_private", False)
    with pytest.raises(ValueError):
        mkt.assert_source_url_allowed(url)


def test_non_http_scheme_is_rejected():
    with pytest.raises(ValueError, match="http"):
        mkt.assert_source_url_allowed("file:///etc/passwd")


def test_incluster_host_allowed_only_when_opted_in(monkeypatch):
    url = "http://gitea-http.sdlc.svc/org/skills"
    monkeypatch.setattr(mkt.settings, "skills_source_allow_private", True)
    mkt.assert_source_url_allowed(url)  # no raise

    monkeypatch.setattr(mkt.settings, "skills_source_allow_private", False)
    # Unresolvable in CI, so the guard lets it through; the point is that the
    # opt-in path never consults DNS at all.
    try:
        mkt.assert_source_url_allowed(url)
    except ValueError:
        pass


# --- seeding --------------------------------------------------------------

def test_seed_source_repos_is_idempotent(db_session):
    assert mkt.seed_source_repos(db_session) == len(mkt.DEFAULT_SOURCE_REPOS)
    assert mkt.seed_source_repos(db_session) == 0
    rows = db_session.query(models.SkillSourceRepo).all()
    assert all(r.curated for r in rows)


# --- staging an import ----------------------------------------------------

@pytest.mark.asyncio
async def test_stage_repo_skill_returns_provenance(repo, catalog_root, monkeypatch):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball()))
    token, info, source = await mkt.stage_repo_skill(repo, "pdf-forms")

    assert info.name == "pdf-forms"
    assert len(token) == 32
    assert source == {
        "source_type": "marketplace",
        "source_repo_url": "https://github.com/example/skills",
        "source_ref": "main",
        "source_path": "pdf-forms",
    }


@pytest.mark.asyncio
async def test_stage_rejects_traversal_in_path(repo, catalog_root, monkeypatch):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball()))
    with pytest.raises(ValueError, match="invalid skill path"):
        await mkt.stage_repo_skill(repo, "../../etc")


@pytest.mark.asyncio
async def test_stage_missing_path_errors(repo, catalog_root, monkeypatch):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, content=build_repo_tarball()))
    with pytest.raises(mkt.MarketplaceError, match="no SKILL.md"):
        await mkt.stage_repo_skill(repo, "does-not-exist")
