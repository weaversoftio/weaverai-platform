from typing import Annotated, Literal

from pydantic import Field

from ..client import request, upload
from ..server import mcp

CatalogType = Literal["components", "databases", "gateway", "common-bs"]


# ---------- users ----------

@mcp.tool
async def management_roles_list() -> list[dict]:
    """Available roles (admin, viewer)."""
    return await request("GET", "/api/management/roles")


@mcp.tool
async def management_users_list() -> list[dict]:
    """All users."""
    return await request("GET", "/api/management/users")


@mcp.tool
async def management_users_create(username: str, password: str, role: str, email: str | None = None, is_active: bool = True) -> dict:
    """Create a user (admin)."""
    body: dict = {"username": username, "password": password, "role": role, "is_active": is_active}
    if email:
        body["email"] = email
    return await request("POST", "/api/management/users", json=body)


@mcp.tool
async def management_users_update(user_id: int, role: str | None = None, password: str | None = None, is_active: bool | None = None) -> dict:
    """Update a user (admin)."""
    body: dict = {}
    if role is not None:
        body["role"] = role
    if password is not None:
        body["password"] = password
    if is_active is not None:
        body["is_active"] = is_active
    return await request("PUT", f"/api/management/users/{user_id}", json=body)


# ---------- catalog file ops ----------

@mcp.tool
async def management_components_overview() -> dict:
    """Enumerate all catalogs and their components (admin)."""
    return await request("GET", "/api/management/components")


@mcp.tool
async def management_files_list(catalog_type: CatalogType, name: str) -> dict:
    """List files for a catalog component (admin)."""
    return await request("GET", f"/api/management/components/{catalog_type}/{name}/files")


@mcp.tool
async def management_files_get(catalog_type: CatalogType, name: str, path: str) -> dict:
    """Read a file from a catalog component (text)."""
    return await request("GET", f"/api/management/components/{catalog_type}/{name}/files/{path}")


@mcp.tool
async def management_files_put(
    catalog_type: CatalogType,
    name: str,
    path: str,
    content: Annotated[str, Field(description="Full text content. Replaces the file.")],
) -> dict:
    """Write a text file (admin)."""
    return await request("PUT", f"/api/management/components/{catalog_type}/{name}/files/{path}", json={"content": content})


@mcp.tool
async def management_files_delete(catalog_type: CatalogType, name: str, path: str) -> dict:
    """Delete a catalog file (admin)."""
    return await request("DELETE", f"/api/management/components/{catalog_type}/{name}/files/{path}")


@mcp.tool
async def management_files_upload(catalog_type: CatalogType, name: str, file_path: str, filename: str | None = None) -> dict:
    """Upload a binary or text file into a component dir (admin)."""
    form = {"filename": filename} if filename else None
    return await upload(f"/api/management/components/{catalog_type}/{name}/files", file_path, form=form)


@mcp.tool
async def management_files_rollout(
    catalog_type: CatalogType,
    name: str,
    path: str,
    strategy: Literal["httproute_only", "full_reinstall"],
    confirm: bool = True,
    variables: dict | None = None,
) -> dict:
    """Trigger helm upgrade after editing a YAML file (admin)."""
    body: dict = {"strategy": strategy, "confirm": confirm}
    if variables is not None:
        body["variables"] = variables
    return await request("POST", f"/api/management/components/{catalog_type}/{name}/files/{path}/rollout", json=body)


@mcp.tool
async def management_component_create(
    category: Annotated[
        str,
        Field(
            description="Concrete catalog category directory, e.g. 'automation', 'code', 'chat', "
            "'ui-monitoring', 'documentation', 'database'. A legacy type like 'components' is "
            "rejected; an unknown name returns a 400 that lists the valid categories."
        ),
    ],
    name: str,
) -> dict:
    """Create an empty component skeleton dir in a catalog category (admin)."""
    return await request("POST", f"/api/management/components/{category}", json={"name": name})


@mcp.tool
async def management_component_delete(catalog_type: CatalogType, name: str) -> dict:
    """Delete an entire component dir (admin)."""
    return await request("DELETE", f"/api/management/components/{catalog_type}/{name}")


# ---------- images ----------

@mcp.tool
async def management_images_scan(catalog_type: CatalogType, name: str) -> dict:
    """Scan component YAML for image refs."""
    return await request("GET", f"/api/management/components/{catalog_type}/{name}/images")


@mcp.tool
async def management_image_push(
    file_path: Annotated[str, Field(description="Path to docker-archive .tar")],
    repository: str,
    tag: str,
) -> dict:
    """Push a docker-archive image to the platform's registry via skopeo (admin)."""
    return await upload("/api/management/images/push", file_path, form={"repository": repository, "tag": tag})


@mcp.tool
async def management_image_preview_update(
    catalog_type: CatalogType, name: str, file: str, yaml_path: str, old_tag: str, new_tag: str
) -> dict:
    """Dry-run rewriting an image tag in a YAML file."""
    return await request(
        "POST",
        f"/api/management/components/{catalog_type}/{name}/images/preview-update",
        json={"file": file, "yaml_path": yaml_path, "old_tag": old_tag, "new_tag": new_tag},
    )


@mcp.tool
async def management_image_apply_update(
    catalog_type: CatalogType, name: str, file: str, yaml_path: str, old_tag: str, new_tag: str
) -> dict:
    """Commit rewriting an image tag in a YAML file (admin)."""
    return await request(
        "POST",
        f"/api/management/components/{catalog_type}/{name}/images/apply-update",
        json={"file": file, "yaml_path": yaml_path, "old_tag": old_tag, "new_tag": new_tag},
    )
