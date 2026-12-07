"""Zot (internal OCI registry) browsing tools -- Docker Registry HTTP API v2,
which Zot implements. Auth is optional: when REGISTRY_USERNAME +
REGISTRY_PASSWORD are set on the dev-mcp pod (see registry_auth.py), every
call uses HTTP Basic. Anonymous access is kept for open registries.

`repository` is "<registry-host>/<path>", e.g.
"weaverai-registry.local/apps/todo-app" -- the same shape publish()'s
image_repository argument takes.
"""

import httpx

from ..registry_auth import registry_basic_auth
from ..server import mcp

_TIMEOUT = 10.0
_MANIFEST_ACCEPT = (
    "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
)


def _split(repository: str) -> tuple[str, str]:
    if "/" not in repository:
        raise RuntimeError(f"repository must be '<host>/<path>', got: {repository!r}")
    host, path = repository.split("/", 1)
    return host, path


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=False, timeout=_TIMEOUT, auth=registry_basic_auth())


@mcp.tool
async def registry_repos_list(registry_host: str) -> dict:
    """List all repositories in the internal registry's catalog.

    Args:
        registry_host: e.g. "weaverai-registry.local" -- the host portion only,
            no repository path (this hits the registry-wide `_catalog` endpoint).
    """
    async with _client() as c:
        r = await c.get(f"https://{registry_host}/v2/_catalog")
        r.raise_for_status()
        return r.json()


@mcp.tool
async def registry_tags_list(repository: str) -> dict:
    """List tags for a repository. `repository`: '<host>/<path>', e.g.
    'weaverai-registry.local/apps/todo-app'."""
    host, path = _split(repository)
    async with _client() as c:
        r = await c.get(f"https://{host}/v2/{path}/tags/list")
        r.raise_for_status()
        return r.json()


@mcp.tool
async def registry_manifest_inspect(repository: str, reference: str) -> dict:
    """Inspect a manifest by tag or digest.

    Returns digest, media_type, and the raw manifest JSON.
    """
    host, path = _split(repository)
    async with _client() as c:
        r = await c.get(
            f"https://{host}/v2/{path}/manifests/{reference}",
            headers={"Accept": _MANIFEST_ACCEPT},
        )
        r.raise_for_status()
        return {
            "digest": r.headers.get("Docker-Content-Digest"),
            "media_type": r.headers.get("Content-Type"),
            "manifest": r.json(),
        }


@mcp.tool
async def registry_tag_delete(repository: str, tag: str) -> dict:
    """Delete a tag from the internal registry.

    Registry v2 deletes are by-digest only, so this resolves `tag` to its
    digest first, then deletes that digest (which removes every tag pointing
    at it, not just this one -- same caveat as `docker manifest rm`/GC in any
    v2 registry).
    """
    host, path = _split(repository)
    async with _client() as c:
        head = await c.get(
            f"https://{host}/v2/{path}/manifests/{tag}",
            headers={"Accept": _MANIFEST_ACCEPT},
        )
        head.raise_for_status()
        digest = head.headers.get("Docker-Content-Digest")
        if not digest:
            raise RuntimeError(f"registry did not return a Docker-Content-Digest for {repository}:{tag}")

        r = await c.delete(f"https://{host}/v2/{path}/manifests/{digest}")
        r.raise_for_status()
        return {"repository": repository, "tag": tag, "digest": digest, "deleted": True}
