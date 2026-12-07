"""
Filesystem root for Helm/pipeline component catalogs (AppsBundle install target).

Production images ship without catalog content; set WEAVERAI_CATALOG_ROOT to a
writable PVC path (e.g. /app/data/weaverai-catalog). Local dev resolves
Installation/apps from the repository or Docker-mounted Installation/.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def get_app_package_root() -> Path:
    """Directory containing the Python package `app` (backend/app)."""
    return Path(__file__).resolve().parent


def get_catalog_root() -> Path:
    """
    Root containing chat/, code/, gateway/, gpu-operator/, etc.

    Resolution order:
    1. WEAVERAI_CATALOG_ROOT if set (created if missing).
    2. <repo>/Installation/apps when running from a git checkout.
    3. <backend>/Installation/apps (e.g. Docker compose mount).
    4. /app/data/weaverai-catalog (slim image + PVC subpath).
    """
    env = os.environ.get("WEAVERAI_CATALOG_ROOT", "").strip()
    if env:
        p = Path(env).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    backend_root = get_app_package_root().parent
    repo_root = backend_root.parent

    for candidate in (
        repo_root / "Installation" / "apps",
        backend_root / "Installation" / "apps",
    ):
        if candidate.is_dir():
            return candidate.resolve()

    fallback = Path("/app/data/weaverai-catalog")
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback.resolve()


def get_docs_root() -> Optional[Path]:
    """Root of the `docs/` tree, for the Platform Assistant's `docs_search` tool.

    Mirrors get_catalog_root()'s resolution order (repo-checkout, then
    Docker-mounted sibling of backend/), but WITHOUT that function's PVC-backed
    fallback: there's no writable-storage equivalent for documentation, so a
    deployment that never mounts `docs/` into the pod simply has none. No CI/
    build step copies `docs/` into the backend image today (the Dockerfile's
    `COPY . .` only copies the `backend/` build context) -- callers must
    tolerate `None` and degrade gracefully, exactly like get_catalog_root()'s
    callers already tolerate a missing catalog. Mounting `docs/` into the
    backend pod (the same way Installation/apps is mounted) is a deployment
    follow-up, not something resolved here.
    """
    backend_root = get_app_package_root().parent
    repo_root = backend_root.parent

    for candidate in (repo_root / "docs", backend_root / "docs"):
        if candidate.is_dir():
            return candidate.resolve()

    return None


def get_mcp_catalog_root() -> Path:
    """Root containing per-MCP catalog entries (Installation/apps/mcp)."""
    root = get_catalog_root() / "mcp"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def get_skills_catalog_root() -> Path:
    """Writable store for installed Agent Skills (<catalog>/skills).

    Layout: skills/<name>/<version>/{SKILL.md, weaverai.yaml, .weaverai-skill.json, ...}
    plus a skills/.staging/<token>/ area used by the preview -> import two-step.

    Note this is a top-level catalog dir with no pipeline.yaml, so "skills" must
    stay in component_service.CATALOG_NON_CATEGORY_TOP_LEVEL or it renders as an
    empty component category in the UI.
    """
    root = get_catalog_root() / "skills"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def get_skills_seed_root() -> Path:
    """Read-only Agent Skills shipped with the apps catalog (offline seed set).

    Lives under _shared/ (like the packaged charts below) so it rides the
    AppsBundle tarball unchanged and is already excluded from the category scan.
    """
    root = get_catalog_root() / "_shared" / "skills"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def get_mcp_chart_path() -> Path:
    """Packaged shared Helm chart used to deploy image-kind MCP Store entries.

    Ships inside the apps catalog itself (Installation/apps/_shared/mcp-server-chart/)
    rather than being referenced from Installation/core, since only the former is
    guaranteed present at runtime (WEAVERAI_CATALOG_ROOT / AppsBundle-delivered).
    """
    chart_dir = get_catalog_root() / "_shared" / "mcp-server-chart"
    charts = sorted(chart_dir.glob("mcp-server-*.tgz"), key=lambda p: p.name, reverse=True)
    if not charts:
        raise FileNotFoundError(
            f"mcp-server chart not found in {chart_dir}; expected a packaged "
            "mcp-server-<version>.tgz shipped with the apps catalog"
        )
    return charts[0].resolve()


def get_generic_app_chart_path() -> Path:
    """Packaged shared Helm chart used to deploy agent-published ("custom" category) apps.

    Ships inside the apps catalog itself (Installation/apps/_shared/generic-app-chart/)
    rather than being referenced from Installation/core, for the same reason as
    get_mcp_chart_path: only the former is guaranteed present at runtime
    (WEAVERAI_CATALOG_ROOT / AppsBundle-delivered).
    """
    chart_dir = get_catalog_root() / "_shared" / "generic-app-chart"
    charts = sorted(chart_dir.glob("generic-app-chart-*.tgz"), key=lambda p: p.name, reverse=True)
    if not charts:
        raise FileNotFoundError(
            f"generic-app chart not found in {chart_dir}; expected a packaged "
            "generic-app-chart-<version>.tgz shipped with the apps catalog"
        )
    return charts[0].resolve()
