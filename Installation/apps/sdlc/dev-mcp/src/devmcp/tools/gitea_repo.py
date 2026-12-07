"""Gitea org/repo/secrets provisioning for dev-mcp's project_create.

Currently 100% manual elsewhere in this repo (setup-gitea-webhooks.sh, raw curl
with admin basic auth against a fixed "sdlc-agent" org) — this is the same idea
done programmatically, scoped to one fixed org ("apps") for agent-created repos.
"""

import os

import httpx
from fastmcp import Context

from ..server import mcp
from ..waip_client import request as waip_request
from . import vcs, workspace

GITEA_URL = os.environ.get("GITEA_URL", "http://gitea-http.platform.svc:3000").rstrip("/")
ORG = os.environ.get("GITEA_ORG", "apps")

_TEMPLATES = ("react", "fastapi")
_TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", "templates")


def _client(token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"{GITEA_URL}/api/v1",
        headers={"Authorization": f"token {token}"} if token else {},
        timeout=30.0,
    )


async def _ensure_org(token: str) -> None:
    async with _client(token) as c:
        r = await c.post("/orgs", json={"username": ORG, "full_name": "Agent-built apps", "visibility": "public"})
        if r.status_code not in (201, 422):  # 422 == already exists
            r.raise_for_status()


async def create_repo(name: str, token: str) -> dict:
    """POST /orgs/{org}/repos — idempotent (409 treated as already-existing)."""
    await _ensure_org(token)
    async with _client(token) as c:
        r = await c.post(f"/orgs/{ORG}/repos", json={"name": name, "auto_init": False, "private": False})
        if r.status_code == 409:
            return {"full_name": f"{ORG}/{name}", "already_existed": True}
        r.raise_for_status()
        return r.json()


async def set_repo_secret(name: str, secret_name: str, value: str, token: str) -> None:
    """PUT /repos/{owner}/{repo}/actions/secrets/{secretname}.

    ASSUMPTION (unverified against a live Gitea instance from here — flagged in
    the design doc's Milestone 1 as something to confirm with one real call):
    Gitea's repo-Actions-secrets API takes a plain {"data": "<value>"} body,
    unlike GitHub's API it does not require libsodium sealed-box encryption of
    the value (the endpoint already requires repo-admin auth over TLS).
    """
    async with _client(token) as c:
        r = await c.put(f"/repos/{ORG}/{name}/actions/secrets/{secret_name}", json={"data": value})
        r.raise_for_status()


def _seed_files(template: str) -> dict[str, str]:
    """Read the vendored template's files into a {relative_path: content} dict:
    the template's own app code/Dockerfile at their authored paths, plus the
    shared CI workflow placed at .gitea/workflows/ci.yml."""
    tdir = os.path.join(_TEMPLATES_DIR, template)
    files: dict[str, str] = {}
    for root, _dirs, names in os.walk(tdir):
        for fname in names:
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, tdir)
            with open(full, "r", encoding="utf-8") as f:
                files[rel] = f.read()

    ci_path = os.path.join(_TEMPLATES_DIR, "common", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as f:
        files[os.path.join(".gitea", "workflows", "ci.yml")] = f.read()
    return files


@mcp.tool
async def project_create(name: str, template: str, ctx: Context) -> dict:
    """Create a new agent-built app: Gitea repo, seeded code + Dockerfile + CI
    workflow, repo secrets, and the platform catalog scaffold. The first push
    (done here) triggers CI's first build+deploy automatically.

    Args:
        name: project/repo name, kebab-case (also becomes the catalog component name)
        template: "react" or "fastapi"
    """
    if template not in _TEMPLATES:
        raise ValueError(f"template must be one of {_TEMPLATES}")
    # Validate before any Gitea call — name is re-validated server-side too (inside
    # the scaffold HTTP call below), but only after create_repo/set_repo_secret would
    # have already run, leaving an orphaned repo+secret on a name Gitea accepts but
    # the backend's stricter regex rejects. Same regex as the backend's; workspace.py
    # already enforces it for `project`, so reuse that validator rather than a third copy.
    workspace._validate_project(name)

    # Confirmed against a real fastmcp install: get_state is a coroutine (like
    # set_state, see server.py) — awaited here, or `token` is a coroutine object
    # and every call below fails deep inside httpx/gitea with a confusing error.
    token = await ctx.get_state("gitea_pat")
    repo = await create_repo(name, token=token)
    await set_repo_secret(name, "WAIP_TOKEN", os.environ.get("WAIP_TOKEN", ""), token=token)

    port = 8000 if template == "fastapi" else 8080
    scaffold_body = {
        "name": name,
        "port": port,
        # image_repository intentionally omitted: the backend resolves the real
        # registry host from Cluster.default_image_registry (falling back to the
        # platform default) — hardcoding it here would silently drift from that
        # on any cluster where the registry has been renamed.
    }
    # PLATFORM_BASE_DOMAIN is set at bootstrap time (see run_dev_mcp_bootstrap_once) to
    # this cluster's actual gateway-reachable domain, e.g. "192.0.2.10.nip.io" — a
    # real one is required for the deployed app to actually be browsable; without it,
    # app_catalog.py falls back to a non-resolvable "<name>.example.com" placeholder.
    base_domain = os.environ.get("PLATFORM_BASE_DOMAIN", "").strip()
    if base_domain:
        scaffold_body["hostname"] = f"{name}.{base_domain}"
    scaffold = await waip_request("POST", "/api/dev-apps/scaffold", json=scaffold_body)

    # CI needs the same resolved registry host to build/push to the right place —
    # pass it through as a repo secret rather than re-hardcoding it in the CI template.
    registry_host = scaffold["image_repository"].split("/", 1)[0]
    await set_repo_secret(name, "REGISTRY_HOST", registry_host, token=token)
    # Zot (and other private registries) reject anonymous push/pull — kaniko's
    # /kaniko/.docker/config.json is built from these secrets in ci.yml.
    registry_user = os.environ.get("REGISTRY_USERNAME", "").strip()
    registry_password = os.environ.get("REGISTRY_PASSWORD", "").strip()
    if registry_user and registry_password:
        await set_repo_secret(name, "REGISTRY_USERNAME", registry_user, token=token)
        await set_repo_secret(name, "REGISTRY_PASSWORD", registry_password, token=token)
        # Full docker config.json — avoids kaniko/shell base64 footguns in CI.
        import base64
        import json

        auth = base64.b64encode(f"{registry_user}:{registry_password}".encode()).decode()
        entry = {"username": registry_user, "password": registry_password, "auth": auth}
        dockerconfig = json.dumps(
            {"auths": {registry_host: entry, f"https://{registry_host}": entry}},
            separators=(",", ":"),
        )
        await set_repo_secret(name, "REGISTRY_DOCKERCONFIG", dockerconfig, token=token)
        await set_repo_secret(
            name,
            "REGISTRY_DOCKERCONFIG_B64",
            base64.b64encode(dockerconfig.encode()).decode(),
            token=token,
        )

    base = await workspace._ensure_checked_out_empty(name)
    for rel_path, content in _seed_files(template).items():
        full = base / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")

    push = await vcs.commit_and_push(str(base), f"{ORG}/{name}", "dev-mcp: initial project scaffold", token=token)

    return {"repo": repo, "scaffold": scaffold, "push": push}
