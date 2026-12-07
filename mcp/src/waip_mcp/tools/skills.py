"""WAIP Agent Skills tools.

Skills are Anthropic Agent Skills (SKILL.md + optional scripts/references/assets)
published to the platform catalog and attached to Open WebUI instances.

Importing one runs third-party-authored content, so the preview -> import
two-step is deliberate: preview first, read the warnings, then import.
"""
from typing import Annotated, Any, Optional

from pydantic import Field

from ..client import endpoint, request, upload
from ..server import mcp


# --- installed skills -----------------------------------------------------

@endpoint("GET", "/api/skills")
@mcp.tool
async def skills_list(
    q: Annotated[Optional[str], Field(description="Substring match on name/description/tags")] = None,
    tag: Optional[str] = None,
) -> list[dict[str, Any]]:
    """List installed Agent Skills (one row per skill, latest version)."""
    params: dict[str, Any] = {}
    if q:
        params["q"] = q
    if tag:
        params["tag"] = tag
    return await request("GET", "/api/skills", params=params or None)


@endpoint("GET", "/api/skills/{name}")
@mcp.tool
async def skills_get(name: str) -> dict[str, Any]:
    """Get full detail (versions, frontmatter, overlay, attachments) for one skill."""
    return await request("GET", f"/api/skills/{name}")


@endpoint("GET", "/api/skills/{name}/versions")
@mcp.tool
async def skills_versions(name: str) -> list[dict[str, Any]]:
    """List all published versions of a skill, newest first."""
    return await request("GET", f"/api/skills/{name}/versions")


@endpoint("GET", "/api/skills/{name}/tree")
@mcp.tool
async def skills_files(name: str, version: Optional[str] = None) -> list[dict[str, Any]]:
    """List a skill version's file tree (SKILL.md, scripts/, references/, assets/)."""
    params = {"version": version} if version else None
    return await request("GET", f"/api/skills/{name}/tree", params=params)


@endpoint("GET", "/api/skills/{name}/file")
@mcp.tool
async def skills_file_read(
    name: str,
    path: Annotated[str, Field(description="Path relative to the skill dir, e.g. 'SKILL.md'")],
    version: Optional[str] = None,
) -> dict[str, Any]:
    """Read one file from a skill. Use path='SKILL.md' for the instructions themselves."""
    params: dict[str, Any] = {"path": path}
    if version:
        params["version"] = version
    return await request("GET", f"/api/skills/{name}/file", params=params)


@endpoint("PATCH", "/api/skills/{name}")
@mcp.tool
async def skills_set_overlay(
    name: str,
    overlay: Annotated[
        dict,
        Field(description="Platform metadata: tags, allowed_roles, approval, display_name, icon"),
    ],
) -> dict[str, Any]:
    """Update a skill's WeaverAI overlay (tags/roles/approval). Merged, not replaced."""
    return await request("PATCH", f"/api/skills/{name}", json={"overlay": overlay})


@endpoint("DELETE", "/api/skills/{name}")
@mcp.tool
async def skills_delete(name: str) -> dict[str, Any]:
    """Delete a skill and all its versions. Fails 409 if it is attached anywhere."""
    return await request("DELETE", f"/api/skills/{name}")


@endpoint("DELETE", "/api/skills/{name}/{version}")
@mcp.tool
async def skills_delete_version(name: str, version: str) -> dict[str, Any]:
    """Delete one version of a skill. Fails 409 if an attachment pins that version."""
    return await request("DELETE", f"/api/skills/{name}/{version}")


# --- upload ---------------------------------------------------------------

@endpoint("POST", "/api/skills/upload")
@mcp.tool
async def skills_upload_preview(
    file_path: Annotated[str, Field(description="Absolute path to a .tar.gz on this machine")],
) -> dict[str, Any]:
    """Stage a skill .tar.gz and return its file tree, SKILL.md and warnings.

    Nothing is published. Returns a staging_token to pass to skills_import.
    """
    return await upload("/api/skills/upload", file_path)


@endpoint("POST", "/api/skills/import")
@mcp.tool
async def skills_import(
    staging_token: Annotated[str, Field(description="From skills_upload_preview or skills_marketplace_preview")],
    name: Optional[str] = None,
    version: Optional[str] = None,
    overlay: Optional[dict] = None,
) -> dict[str, Any]:
    """Publish a previously staged skill. Review the preview's warnings first."""
    body: dict[str, Any] = {"staging_token": staging_token}
    if name is not None:
        body["name"] = name
    if version is not None:
        body["version"] = version
    if overlay is not None:
        body["overlay"] = overlay
    return await request("POST", "/api/skills/import", json=body)


# --- marketplace ----------------------------------------------------------

@endpoint("GET", "/api/skills/marketplace/status")
@mcp.tool
async def skills_marketplace_status() -> dict[str, Any]:
    """Report whether the skills marketplace is enabled and reachable (air-gap check)."""
    return await request("GET", "/api/skills/marketplace/status")


@endpoint("GET", "/api/skills/marketplace/repos")
@mcp.tool
async def skills_sources_list() -> list[dict[str, Any]]:
    """List configured git repositories used as skill marketplace sources."""
    return await request("GET", "/api/skills/marketplace/repos")


@endpoint("POST", "/api/skills/marketplace/repos")
@mcp.tool
async def skills_sources_add(
    name: str,
    repo_url: Annotated[str, Field(description="https:// URL of a git repo containing skills")],
    provider: Annotated[str, Field(description="github | gitea | generic")] = "github",
    ref: str = "main",
    subdir: Annotated[Optional[str], Field(description="Only scan this path in the repo")] = None,
) -> dict[str, Any]:
    """Add a git repo as a skills marketplace source (admin)."""
    body: dict[str, Any] = {"name": name, "repo_url": repo_url, "provider": provider, "ref": ref}
    if subdir is not None:
        body["subdir"] = subdir
    return await request("POST", "/api/skills/marketplace/repos", json=body)


@endpoint("PATCH", "/api/skills/marketplace/repos/{repo_id}")
@mcp.tool
async def skills_sources_update(
    repo_id: int,
    name: Optional[str] = None,
    ref: Optional[str] = None,
    subdir: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> dict[str, Any]:
    """Update a marketplace source. Only the fields you pass are changed."""
    body: dict[str, Any] = {}
    for key, value in (("name", name), ("ref", ref), ("subdir", subdir), ("enabled", enabled)):
        if value is not None:
            body[key] = value
    return await request("PATCH", f"/api/skills/marketplace/repos/{repo_id}", json=body)


@endpoint("DELETE", "/api/skills/marketplace/repos/{repo_id}")
@mcp.tool
async def skills_sources_delete(repo_id: int) -> dict[str, Any]:
    """Remove a marketplace source. Already-imported skills are unaffected.

    Fails 409 for curated sources — disable them with skills_sources_update instead.
    """
    return await request("DELETE", f"/api/skills/marketplace/repos/{repo_id}")


@endpoint("GET", "/api/skills/marketplace/repos/{repo_id}/skills")
@mcp.tool
async def skills_marketplace_browse(
    repo_id: int,
    refresh: Annotated[bool, Field(description="Bypass the 15-minute index cache")] = False,
) -> list[dict[str, Any]]:
    """List importable skills in a marketplace source. 503 when there is no egress."""
    return await request(
        "GET",
        f"/api/skills/marketplace/repos/{repo_id}/skills",
        params={"refresh": str(refresh).lower()},
    )


@endpoint("POST", "/api/skills/marketplace/preview")
@mcp.tool
async def skills_marketplace_preview(
    source_id: int,
    path: Annotated[str, Field(description="Skill path within the repo, from skills_marketplace_browse")],
) -> dict[str, Any]:
    """Stage a marketplace skill for review. Returns a staging_token for skills_import.

    Read the returned `warnings` before importing — a skill can carry executable
    scripts that an agent may later run.
    """
    return await request(
        "POST", "/api/skills/marketplace/preview", json={"source_id": source_id, "path": path}
    )


# --- Open WebUI instances + attachments ----------------------------------

@endpoint("GET", "/api/skills/bridge/status")
@mcp.tool
async def skills_bridge_status() -> dict[str, Any]:
    """Report whether Open WebUI is installed and how its skills tool is synced."""
    return await request("GET", "/api/skills/bridge/status")


@endpoint("GET", "/api/skills/instances")
@mcp.tool
async def skills_instances_list() -> list[dict[str, Any]]:
    """List Open WebUI instances skills can be attached to. Never returns API keys."""
    return await request("GET", "/api/skills/instances")


@endpoint("POST", "/api/skills/instances")
@mcp.tool
async def skills_instance_upsert(
    name: str = "open-webui",
    base_url: Annotated[Optional[str], Field(description="Override the in-cluster Service URL")] = None,
    namespace: Optional[str] = None,
    api_key: Annotated[Optional[str], Field(description="Open WebUI API key (sk-...), stored encrypted")] = None,
) -> dict[str, Any]:
    """Register or update an Open WebUI instance. Upserts on name."""
    body: dict[str, Any] = {"name": name}
    for key, value in (("base_url", base_url), ("namespace", namespace), ("api_key", api_key)):
        if value is not None:
            body[key] = value
    return await request("POST", "/api/skills/instances", json=body)


@endpoint("POST", "/api/skills/instances/{instance_id}/sync-tool")
@mcp.tool
async def skills_sync_tool(instance_id: int) -> dict[str, Any]:
    """Push (or refresh) the WeaverAI Skills tool into an Open WebUI instance."""
    return await request("POST", f"/api/skills/instances/{instance_id}/sync-tool", json={})


@endpoint("DELETE", "/api/skills/instances/{instance_id}/tool")
@mcp.tool
async def skills_remove_tool(instance_id: int) -> dict[str, Any]:
    """Remove the WeaverAI Skills tool from an Open WebUI instance and revoke its token."""
    return await request("DELETE", f"/api/skills/instances/{instance_id}/tool")


@endpoint("GET", "/api/skills/instances/{instance_id}/attachments")
@mcp.tool
async def skills_attachments(instance_id: int) -> list[dict[str, Any]]:
    """List the skills attached to one Open WebUI instance."""
    return await request("GET", f"/api/skills/instances/{instance_id}/attachments")


@endpoint("POST", "/api/skills/instances/{instance_id}/attachments")
@mcp.tool
async def skills_attach(
    instance_id: int,
    skill_name: str,
    pinned_version: Annotated[
        Optional[str], Field(description="Pin a version; omit to always follow the latest")
    ] = None,
) -> dict[str, Any]:
    """Attach a skill to an Open WebUI instance. Takes effect immediately, no redeploy."""
    body: dict[str, Any] = {"skill_name": skill_name}
    if pinned_version is not None:
        body["pinned_version"] = pinned_version
    return await request("POST", f"/api/skills/instances/{instance_id}/attachments", json=body)


@endpoint("DELETE", "/api/skills/instances/{instance_id}/attachments/{skill_name}")
@mcp.tool
async def skills_detach(instance_id: int, skill_name: str) -> dict[str, Any]:
    """Detach a skill from an Open WebUI instance. Takes effect immediately."""
    return await request(
        "DELETE", f"/api/skills/instances/{instance_id}/attachments/{skill_name}"
    )
