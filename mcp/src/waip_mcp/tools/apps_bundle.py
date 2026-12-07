import json as _json
from typing import Annotated

from pydantic import Field

from ..client import upload
from ..server import mcp


@mcp.tool
async def apps_bundle_preview(file_path: str) -> dict:
    """Extract a bundle .tar.gz and return its manifest.json without modifying the catalog."""
    return await upload("/api/apps-bundle/preview", file_path)


@mcp.tool
async def apps_bundle_apply(
    file_path: Annotated[str, Field(description="Absolute path to bundle .tar.gz")],
    registry_host: Annotated[str, Field(description="Target registry hostname for image push and YAML rewrite")],
    push_images: bool = False,
    sync_catalog: bool = True,
    rewrite_images: bool = True,
    registry_user: str | None = None,
    registry_password: str | None = None,
    dest_tls_verify: bool = True,
    old_registry_prefix: str = "weaverai-registry.local",
    selected_paths: Annotated[list[str] | None, Field(description="Component paths to apply (e.g. ['automation/coworker']). None = all.")] = None,
) -> dict:
    """Push images, rewrite registry refs in YAML, sync catalog dirs into the platform's writable catalog."""
    form: dict[str, str] = {
        "registry_host": registry_host,
        "push_images": "true" if push_images else "false",
        "sync_catalog": "true" if sync_catalog else "false",
        "rewrite_images": "true" if rewrite_images else "false",
        "dest_tls_verify": "true" if dest_tls_verify else "false",
        "old_registry_prefix": old_registry_prefix,
    }
    if registry_user:
        form["registry_user"] = registry_user
    if registry_password:
        form["registry_password"] = registry_password
    if selected_paths is not None:
        form["selected_paths_json"] = _json.dumps(selected_paths)
    return await upload("/api/apps-bundle/apply", file_path, form=form)
