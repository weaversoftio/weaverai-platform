"""ci_status/status/logs — visibility into what CI and the platform's own tracked
install already did (CI drives build+deploy on every push for repos using the
vendored .gitea/workflows/ci.yml template — see gitea_repo.py/vcs.py).

publish — a separate path for apps whose image is already built and pushed
somewhere the cluster can pull from (no build step here; see build-and-push's
kaniko action or dev-mcp's ci.yml template if the image still needs building).
Wraps the same two REST calls CI itself makes: POST /api/dev-apps/scaffold
(idempotent — ensures the catalog entry exists) then POST
/api/components/{name}/install, upgrading in place if already installed."""

import asyncio
import logging
import time

import httpx
from fastmcp import Context

from ..registry_auth import registry_basic_auth
from ..server import mcp
from ..waip_client import request as waip_request
from . import gitea_repo

# Gitea Actions has three related ID spaces that look interchangeable but aren't:
#   /actions/runs  -> workflow-run ids (what ci_status/ci_logs use)
#   /actions/runs/{run_id}/jobs -> job ids for that run
#   /actions/tasks -> a separate "task" list whose ids are NOT valid for /jobs/{id}/logs
# Confirmed against the live demo Gitea: logs live at
#   GET /repos/{owner}/{repo}/actions/jobs/{job_id}/logs
# and require write:repository (already in gitea_auth.SCOPES).


async def _list_workflow_runs(c: httpx.AsyncClient, project: str) -> list[dict]:
    r = await c.get(f"/repos/{gitea_repo.ORG}/{project}/actions/runs")
    r.raise_for_status()
    return r.json().get("workflow_runs", []) or []


@mcp.tool
async def ci_status(project: str, ctx: Context) -> dict:
    """Latest Gitea Actions run state + conclusion for a project's repo."""
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        runs = await _list_workflow_runs(c, project)
    if not runs:
        return {"status": "no_runs"}
    latest = runs[0]
    return {"status": latest.get("status"), "conclusion": latest.get("conclusion"), "run_id": latest.get("id")}


@mcp.tool
async def ci_logs(project: str, ctx: Context, run_id: int | None = None) -> dict:
    """Raw build log text for a Gitea Actions run -- use this to see *why* a
    build failed, not just its conclusion (that's what ci_status gives you).

    Resolves `run_id` via `GET /actions/runs`, lists that run's jobs via
    `GET /actions/runs/{run_id}/jobs`, then downloads each job's log from
    `GET /actions/jobs/{job_id}/logs` (Gitea's real log-download route —
    `/actions/tasks/{id}/logs` 404s on this instance). `run_id` defaults to
    the latest workflow run if omitted. Multi-job runs are concatenated with
    a `=== job: {name} ===` header per job.
    """
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        if run_id is None:
            runs = await _list_workflow_runs(c, project)
            if not runs:
                return {"status": "no_runs"}
            run_id = runs[0]["id"]

        jobs_r = await c.get(f"/repos/{gitea_repo.ORG}/{project}/actions/runs/{run_id}/jobs")
        if jobs_r.status_code == 404:
            raise RuntimeError(
                f"no jobs found for workflow run {run_id} — pass a run_id from "
                "ci_status/ci_runs_list (workflow-run id), not an /actions/tasks id"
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
            log_r = await c.get(f"/repos/{gitea_repo.ORG}/{project}/actions/jobs/{job_id}/logs")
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
async def ci_runs_list(project: str, ctx: Context, limit: int = 10) -> list[dict]:
    """List recent Gitea Actions runs, most recent first: [{run_id, status, conclusion}, ...].

    Same `/actions/runs` endpoint as ci_status — this just returns more than
    the single latest entry.
    """
    async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
        runs = await _list_workflow_runs(c, project)
    return [
        {"run_id": run.get("id"), "status": run.get("status"), "conclusion": run.get("conclusion")}
        for run in runs[:limit]
    ]


# Statuses a run can still be moving through — anything else (success, failure,
# cancelled, completed, skipped, ...) is treated as terminal. Invert the check
# rather than allow-listing terminal names: safer against vocabulary drift,
# since an unrecognized *non-terminal* name would otherwise make this return
# immediately instead of actually waiting.
_CI_RUN_IN_PROGRESS = {"waiting", "running", "pending", "blocked", "queued", "in_progress"}


@mcp.tool
async def ci_run_watch(
    project: str,
    ctx: Context,
    run_id: int | None = None,
    timeout_s: int = 300,
    poll_interval_s: int = 5,
) -> dict:
    """Poll a Gitea Actions run until it finishes (or `timeout_s` elapses).

    Saves an agent from hand-rolling its own ci_status poll loop after a
    push. `run_id` defaults to the latest run, same as ci_status/ci_logs.
    Returns the same shape as ci_status, plus `timed_out: true` if the
    deadline passed while the run was still in progress.
    """
    elapsed = 0
    while True:
        async with gitea_repo._client(await ctx.get_state("gitea_pat")) as c:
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


@mcp.tool
async def status(project: str) -> dict:
    """Status snapshot for the installed catalog component: install state, pipeline metadata."""
    return await waip_request("GET", f"/api/components/{project}/status")


async def _registry_tag_exists(image_repository: str, image_tag: str) -> bool | None:
    """Check the registry for `image_tag` under `image_repository`.

    Returns True/False when the registry answered definitively, or None if the
    probe itself failed for an unrelated reason (DNS, timeout, 5xx, etc.) —
    callers should fail open (proceed) on None rather than block a legitimate
    deploy on a flaky pre-check.
    """
    if "/" not in image_repository:
        return None
    registry_host, repo_path = image_repository.split("/", 1)
    url = f"https://{registry_host}/v2/{repo_path}/tags/list"
    try:
        async with httpx.AsyncClient(verify=False, timeout=5.0, auth=registry_basic_auth()) as c:
            r = await c.get(url)
        if r.status_code == 404:
            return False
        r.raise_for_status()
        tags = r.json().get("tags") or []
        return image_tag in tags
    except Exception:
        logging.getLogger(__name__).warning(
            f"Registry tag-list probe failed for {image_repository}; proceeding without the check",
            exc_info=True,
        )
        return None


@mcp.tool
async def publish(
    project: str,
    image_repository: str,
    image_tag: str,
    category: str = "custom",
    port: int = 8080,
    hostname: str | None = None,
) -> dict:
    """Publish or update a pre-built app image on the platform.

    Deploys `{image_repository}:{image_tag}` as `project` — the image must already
    be pushed somewhere the cluster can pull from (typically weaverai-registry.local);
    this does not build anything. Safe to call repeatedly: the first call scaffolds
    the catalog entry and installs, later calls with a new image_tag upgrade the
    running deployment in place. `hostname` defaults to `{project}.example.com` if
    omitted — pass a real one to reach the app from outside the cluster.
    """
    tag_exists = await _registry_tag_exists(image_repository, image_tag)
    if tag_exists is False:
        raise RuntimeError(
            f"{image_repository}:{image_tag} not found in the registry — push it before calling publish()"
        )

    await waip_request(
        "POST",
        "/api/dev-apps/scaffold",
        json={
            "name": project,
            "category": category,
            "port": port,
            "image_repository": image_repository,
            "hostname": hostname,
        },
    )

    variables = {"IMAGE_REPOSITORY": image_repository, "IMAGE_TAG": image_tag, "NAMESPACE": "apps"}
    # Clear a stuck prior install so Custom Apps accepts this deploy (otherwise
    # POST /install returns 400 "Installation already in progress").
    try:
        await waip_request("POST", f"/api/components/{project}/clear-installation-state")
    except httpx.HTTPStatusError:
        pass

    try:
        start = await waip_request(
            "POST",
            f"/api/components/{project}/install",
            json={"reinstall_upgrade": True, "variables": variables},
        )
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 400:
            raise
        # Not yet installed (scaffold alone doesn't install) — plain install instead.
        try:
            await waip_request("POST", f"/api/components/{project}/clear-installation-state")
        except httpx.HTTPStatusError:
            pass
        start = await waip_request(
            "POST",
            f"/api/components/{project}/install",
            json={"variables": variables},
        )

    # Wait until Custom Apps shows completed — matching CI's deploy job so a
    # "published" app is actually installed in the catalog, not just started.
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        st = await waip_request("GET", f"/api/components/{project}/status")
        state = (st.get("installation_state") or st.get("status") or "").lower()
        if state in ("completed", "installed"):
            return {"install_start": start, "status": st}
        if state == "failed":
            raise RuntimeError(f"Custom Apps install failed for {project}: {st}")
        await asyncio.sleep(5)
    raise RuntimeError(f"Timed out waiting for Custom Apps install of {project}")


@mcp.tool
async def logs(project: str, tail_lines: int = 200) -> dict:
    """Pod logs for the installed component (looks up the deployment's pod first)."""
    dep = await waip_request("GET", f"/api/components/{project}/deployment")
    pods = dep.get("pods") or []
    if not pods:
        return {"error": "no pods found"}
    pod_name = pods[0]["name"]
    try:
        return await waip_request(
            "GET", f"/api/components/{project}/pods/{pod_name}/logs", params={"tail_lines": tail_lines}
        )
    except httpx.HTTPStatusError as e:
        return {"error": e.response.json().get("detail", str(e))}
