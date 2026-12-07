"""AppPilot lifecycle tools — create/list/status/logs/deploy/build/delete + CI.

All WAIP calls use `/api/apppilot/...` only. Never `/api/components` or
`/api/dev-apps`. Updates are workspace edit + commit_and_push (no app_update).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from pathlib import Path

import httpx
from fastmcp import Context

from ..server import mcp
from ..waip_client import request as waip_request
from . import vcs, workspace

GITEA_URL = os.environ.get("GITEA_URL", "http://gitea-http.platform.svc:3000").rstrip("/")
ORG = os.environ.get("GITEA_ORG", "apps")

_TEMPLATES = ("react", "fastapi")
_TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "templates"

# Statuses a CI run can still be moving through — anything else is terminal.
_CI_RUN_IN_PROGRESS = {"waiting", "running", "pending", "blocked", "queued", "in_progress"}


def _client(token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"{GITEA_URL}/api/v1",
        headers={"Authorization": f"token {token}"} if token else {},
        timeout=30.0,
    )


async def create_repo(name: str, token: str) -> dict:
    """POST /orgs/{org}/repos — org must already exist (no create-org)."""
    async with _client(token) as c:
        r = await c.post(f"/orgs/{ORG}/repos", json={"name": name, "auto_init": False, "private": False})
        if r.status_code == 409:
            return {"full_name": f"{ORG}/{name}", "already_existed": True}
        r.raise_for_status()
        return r.json()


async def delete_repo(name: str, token: str) -> None:
    """DELETE /repos/{org}/{name} — ignore 404."""
    async with _client(token) as c:
        r = await c.delete(f"/repos/{ORG}/{name}")
        if r.status_code == 404:
            return
        r.raise_for_status()


async def set_repo_secret(name: str, secret_name: str, value: str, token: str) -> None:
    """PUT /repos/{owner}/{repo}/actions/secrets/{secretname}."""
    async with _client(token) as c:
        r = await c.put(f"/repos/{ORG}/{name}/actions/secrets/{secret_name}", json={"data": value})
        r.raise_for_status()


def _seed_files(template: str) -> dict[str, str]:
    """Read the vendored template's files + shared CI workflow."""
    tdir = _TEMPLATES_DIR / template
    files: dict[str, str] = {}
    for root, _dirs, names in os.walk(tdir):
        for fname in names:
            full = Path(root) / fname
            # as_posix so seeded paths are repo-style even on Windows.
            rel = full.relative_to(tdir).as_posix()
            files[rel] = full.read_text(encoding="utf-8")

    # Seed both names: agents often create/look for build.yml with a broken
    # setup-node workflow; shipping the kaniko pipeline under both paths (with
    # shared concurrency in the YAML) keeps CI air-gap safe for every new app.
    for wf in ("ci.yml", "build.yml"):
        files[f".gitea/workflows/{wf}"] = (_TEMPLATES_DIR / "common" / wf).read_text(
            encoding="utf-8"
        )
    return files


async def _set_registry_secrets(name: str, registry_host: str, token: str) -> None:
    await set_repo_secret(name, "REGISTRY_HOST", registry_host, token=token)
    registry_user = os.environ.get("REGISTRY_USERNAME", "").strip()
    registry_password = os.environ.get("REGISTRY_PASSWORD", "").strip()
    if not (registry_user and registry_password):
        return
    await set_repo_secret(name, "REGISTRY_USERNAME", registry_user, token=token)
    await set_repo_secret(name, "REGISTRY_PASSWORD", registry_password, token=token)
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


async def _list_workflow_runs(c: httpx.AsyncClient, project: str) -> list[dict]:
    r = await c.get(f"/repos/{ORG}/{project}/actions/runs")
    r.raise_for_status()
    return r.json().get("workflow_runs", []) or []


@mcp.tool
async def app_create(name: str, template: str, ctx: Context) -> dict:
    """Create a new AppPilot app: Gitea repo, seeded code + CI, secrets, scaffold.

    The Gitea org (default `apps`) must already exist — this does not create it.
    The first push triggers CI's first build+deploy automatically.

    Args:
        name: project/repo name, kebab-case
        template: "react" or "fastapi"
    """
    if template not in _TEMPLATES:
        raise ValueError(f"template must be one of {_TEMPLATES}")
    workspace._validate_project(name)

    token = await ctx.get_state("gitea_pat")
    repo = await create_repo(name, token=token)
    await set_repo_secret(name, "WAIP_TOKEN", os.environ.get("WAIP_TOKEN", ""), token=token)
    # CI's deploy job defaults to the internal backend if this is missing.
    # Always write the pod's WAIP_BASE_URL so any
    # retargeted install deploys against the same API the MCP used to scaffold.
    await set_repo_secret(
        name,
        "WAIP_BASE_URL",
        os.environ.get("WAIP_BASE_URL", "").rstrip("/"),
        token=token,
    )

    port = 8000 if template == "fastapi" else 8080
    scaffold_body: dict = {"port": port}
    base_domain = os.environ.get("PLATFORM_BASE_DOMAIN", "").strip()
    if base_domain:
        scaffold_body["hostname"] = f"{name}.{base_domain}"
    scaffold = await waip_request("POST", f"/api/apppilot/apps/{name}/scaffold", json=scaffold_body)

    registry_host = scaffold["image_repository"].split("/", 1)[0]
    await _set_registry_secrets(name, registry_host, token)

    # A new Open WebUI chat often retries app_create for an app that already
    # exists. Re-seeding the stock template would overwrite real source (and
    # a stale workspace then fails push with "fetch first"). Refresh secrets
    # and catalog, but leave the repo contents alone.
    if repo.get("already_existed"):
        return {
            "repo": repo,
            "scaffold": scaffold,
            "push": {"ok": True, "skipped": "repo already exists"},
        }

    base = await workspace._ensure_checked_out_empty(name)
    for rel_path, content in _seed_files(template).items():
        full = base / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")

    push = await vcs.commit_and_push(
        str(base), f"{ORG}/{name}", "apppilot: initial project scaffold", token=token
    )
    return {"repo": repo, "scaffold": scaffold, "push": push}


@mcp.tool
async def app_list() -> list:
    """List AppPilot custom apps known to the platform."""
    return await waip_request("GET", "/api/apppilot/apps")


@mcp.tool
async def app_status(name: str) -> dict:
    """Status snapshot for an AppPilot app: install state, pipeline metadata."""
    return await waip_request("GET", f"/api/apppilot/apps/{name}/status")


@mcp.tool
async def app_logs(name: str, tail_lines: int = 200) -> dict:
    """Pod logs for a deployed AppPilot app."""
    return await waip_request(
        "GET", f"/api/apppilot/apps/{name}/logs", params={"tail_lines": tail_lines}
    )


@mcp.tool
async def app_deploy(
    name: str,
    image_repository: str,
    image_tag: str,
    port: int = 8080,
    hostname: str | None = None,
) -> dict:
    """Deploy or upgrade a pre-built app image via /api/apppilot.

    Scaffolds if needed, then install with upgrade→plain fallback.
    Variables sent: IMAGE_TAG, IMAGE_REPOSITORY only (NAMESPACE is forced
    server-side — do not send it).
    """
    scaffold_body: dict = {"port": port}
    if hostname:
        scaffold_body["hostname"] = hostname
    await waip_request("POST", f"/api/apppilot/apps/{name}/scaffold", json=scaffold_body)

    variables = {"IMAGE_REPOSITORY": image_repository, "IMAGE_TAG": image_tag}
    try:
        await waip_request("POST", f"/api/apppilot/apps/{name}/clear-installation-state")
    except httpx.HTTPStatusError:
        pass

    try:
        start = await waip_request(
            "POST",
            f"/api/apppilot/apps/{name}/install",
            json={"reinstall_upgrade": True, "variables": variables},
        )
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 400:
            raise
        try:
            await waip_request("POST", f"/api/apppilot/apps/{name}/clear-installation-state")
        except httpx.HTTPStatusError:
            pass
        start = await waip_request(
            "POST",
            f"/api/apppilot/apps/{name}/install",
            json={"variables": variables},
        )

    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        st = await waip_request("GET", f"/api/apppilot/apps/{name}/status")
        state = (st.get("installation_state") or st.get("status") or "").lower()
        if state in ("completed", "installed"):
            return {"install_start": start, "status": st}
        if state == "failed":
            raise RuntimeError(f"AppPilot install failed for {name}: {st}")
        await asyncio.sleep(5)
    raise RuntimeError(f"Timed out waiting for AppPilot install of {name}")


@mcp.tool
async def app_build(name: str, ctx: Context) -> dict:
    """Trigger CI with an empty commit + push, then watch the run to completion."""
    token = await ctx.get_state("gitea_pat")
    async with workspace._lock(name):
        base = await workspace._ensure_checked_out(name, token)
        push = await vcs.empty_commit_and_push(
            str(base), f"{ORG}/{name}", "apppilot: rebuild", token=token
        )
    if not push.get("ok"):
        return {"push": push, "ci": None}
    ci = await ci_run_watch(name, ctx=ctx)
    return {"push": push, "ci": ci}


@mcp.tool
async def app_delete(name: str, ctx: Context) -> dict:
    """Delete the AppPilot catalog entry (and uninstall) then the Gitea repo."""
    deleted = await waip_request("DELETE", f"/api/apppilot/apps/{name}")
    token = await ctx.get_state("gitea_pat")
    await delete_repo(name, token=token)
    return {"waip": deleted, "gitea_repo_deleted": True}


@mcp.tool
async def ci_status(project: str, ctx: Context) -> dict:
    """Latest Gitea Actions run state + conclusion for an app's repo."""
    async with _client(await ctx.get_state("gitea_pat")) as c:
        runs = await _list_workflow_runs(c, project)
    if not runs:
        return {"status": "no_runs"}
    latest = runs[0]
    return {"status": latest.get("status"), "conclusion": latest.get("conclusion"), "run_id": latest.get("id")}


@mcp.tool
async def ci_logs(project: str, ctx: Context, run_id: int | None = None) -> dict:
    """Raw build log text for a Gitea Actions run."""
    async with _client(await ctx.get_state("gitea_pat")) as c:
        if run_id is None:
            runs = await _list_workflow_runs(c, project)
            if not runs:
                return {"status": "no_runs"}
            run_id = runs[0]["id"]

        jobs_r = await c.get(f"/repos/{ORG}/{project}/actions/runs/{run_id}/jobs")
        if jobs_r.status_code == 404:
            raise RuntimeError(
                f"no jobs found for workflow run {run_id} — pass a run_id from "
                "ci_status (workflow-run id), not an /actions/tasks id"
            )
        jobs_r.raise_for_status()
        jobs = jobs_r.json().get("jobs") or []
        if not jobs:
            raise RuntimeError(f"workflow run {run_id} has no jobs yet (still queued?)")

        chunks: list[str] = []
        job_ids: list[int] = []
        for job in jobs:
            job_id = job.get("id")
            job_name = job.get("name") or str(job_id)
            if job_id is None:
                continue
            log_r = await c.get(f"/repos/{ORG}/{project}/actions/jobs/{job_id}/logs")
            if log_r.status_code == 404:
                chunks.append(f"=== job: {job_name} ===\n(logs not available yet)\n")
                continue
            log_r.raise_for_status()
            job_ids.append(job_id)
            chunks.append(f"=== job: {job_name} ===\n{log_r.text}")

        if not chunks:
            raise RuntimeError(f"could not download any job logs for workflow run {run_id}")
        return {"run_id": run_id, "job_ids": job_ids, "logs": "\n".join(chunks)}


@mcp.tool
async def ci_run_watch(
    project: str,
    ctx: Context,
    run_id: int | None = None,
    timeout_s: int = 300,
    poll_interval_s: int = 5,
) -> dict:
    """Poll a Gitea Actions run until it finishes (or `timeout_s` elapses)."""
    elapsed = 0
    while True:
        async with _client(await ctx.get_state("gitea_pat")) as c:
            runs = await _list_workflow_runs(c, project)
        if not runs:
            return {"status": "no_runs"}
        run = next((r for r in runs if r.get("id") == run_id), runs[0]) if run_id is not None else runs[0]
        run_id = run.get("id")

        if (run.get("status") or "").lower() not in _CI_RUN_IN_PROGRESS:
            return {"status": run.get("status"), "conclusion": run.get("conclusion"), "run_id": run_id}
        if elapsed >= timeout_s:
            return {
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "run_id": run_id,
                "timed_out": True,
            }
        await asyncio.sleep(poll_interval_s)
        elapsed += poll_interval_s
