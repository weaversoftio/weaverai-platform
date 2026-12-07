import os
import tempfile
import logging
from typing import Optional, Dict, Literal, List

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.database import get_db
from app import models, schemas
from app.services import component_service, installation_service, platform_settings_service
from app.services.cluster_service import get_current_cluster_info
from app.services.auth_service import hash_password

from app.services.management_service import (
    list_all_components,
    list_component_files,
    read_component_file,
    write_component_file,
    create_component_file,
    upload_component_file,
    delete_component_file,
    create_component,
    delete_component,
    scan_component_images,
    push_image_to_registry,
    preview_image_update,
    apply_image_update,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/management", tags=["management"])


def require_admin(request: Request):
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


# --- User/Role management (admin-only) ---


class RoleResponse(BaseModel):
    id: int
    name: str


class UserResponse(BaseModel):
    id: int
    username: str
    email: Optional[str] = None
    role: str
    is_active: bool


class UserCreateRequest(BaseModel):
    username: str
    password: str
    role: Literal["admin", "viewer"]
    email: Optional[str] = None
    is_active: bool = True


class UserUpdateRequest(BaseModel):
    role: Optional[Literal["admin", "viewer"]] = None
    password: Optional[str] = None
    is_active: Optional[bool] = None


@router.get("/roles", response_model=List[RoleResponse])
def list_roles(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    roles = db.query(models.Role).order_by(models.Role.name.asc()).all()
    return [RoleResponse(id=r.id, name=r.name) for r in roles]


@router.get("/users", response_model=List[UserResponse])
def list_users(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    users = db.query(models.User).order_by(models.User.id.asc()).all()
    out: List[UserResponse] = []
    for u in users:
        # Hide system service accounts (svc-*) from the admin UI.
        if u.username.startswith("svc-"):
            continue
        role = db.query(models.Role).filter(models.Role.id == u.role_id).first()
        out.append(
            UserResponse(
                id=u.id,
                username=u.username,
                email=u.email,
                role=role.name if role else "unknown",
                is_active=u.is_active,
            )
        )
    return out


@router.post("/users", response_model=UserResponse)
def create_user(request: Request, body: UserCreateRequest, db: Session = Depends(get_db)):
    require_admin(request)

    existing = db.query(models.User).filter(models.User.username == body.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="Username already exists")

    role = db.query(models.Role).filter(models.Role.name == body.role).first()
    if not role:
        raise HTTPException(status_code=400, detail="Unknown role")

    user = models.User(
        username=body.username,
        email=body.email,
        password_hash=hash_password(body.password),
        is_active=body.is_active,
        role_id=role.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return UserResponse(id=user.id, username=user.username, email=user.email, role=body.role, is_active=user.is_active)


@router.put("/users/{user_id}", response_model=UserResponse)
def update_user(
    request: Request,
    user_id: int,
    body: UserUpdateRequest,
    db: Session = Depends(get_db),
):
    require_admin(request)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.username.startswith("svc-"):
        raise HTTPException(status_code=400, detail="system service users cannot be modified/deleted")

    if body.role:
        role = db.query(models.Role).filter(models.Role.name == body.role).first()
        if not role:
            raise HTTPException(status_code=400, detail="Unknown role")
        user.role_id = role.id

    if body.password:
        user.password_hash = hash_password(body.password)

    if body.is_active is not None:
        user.is_active = body.is_active

    db.commit()
    db.refresh(user)

    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        role=role.name if role else "unknown",
        is_active=user.is_active,
    )


@router.delete("/users/{user_id}")
def delete_user(request: Request, user_id: int, db: Session = Depends(get_db)):
    require_admin(request)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.username.startswith("svc-"):
        raise HTTPException(status_code=400, detail="system service users cannot be modified/deleted")

    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    if role and role.name == "admin" and user.is_active:
        admin_role = db.query(models.Role).filter(models.Role.name == "admin").first()
        if admin_role:
            admin_count = (
                db.query(models.User)
                .filter(models.User.role_id == admin_role.id, models.User.is_active == True)
                .count()
            )
            if admin_count <= 1:
                raise HTTPException(status_code=400, detail="Cannot delete the last active admin user")

    db.query(models.RefreshToken).filter(models.RefreshToken.user_id == user_id).delete()
    db.query(models.AccessToken).filter(models.AccessToken.user_id == user_id).delete()
    db.query(models.ServiceToken).filter(models.ServiceToken.created_by_user_id == user_id).update(
        {models.ServiceToken.created_by_user_id: None}
    )
    db.delete(user)
    db.commit()

    return {"success": True}


# --- Platform settings (admin-only) ---


@router.get("/platform-settings", response_model=schemas.PlatformSettingsResponse)
def get_platform_settings(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    row = platform_settings_service.get_or_create_settings(db)
    return schemas.PlatformSettingsResponse(**platform_settings_service.settings_to_response(row))


@router.put("/platform-settings", response_model=schemas.PlatformSettingsResponse)
def update_platform_settings(
    request: Request,
    body: schemas.PlatformSettingsUpdate,
    db: Session = Depends(get_db),
):
    require_admin(request)
    try:
        row = platform_settings_service.update_settings(
            db,
            default_namespace=body.default_namespace,
            gallery_ephemeral_bucket=body.gallery_ephemeral_bucket,
            gallery_ephemeral_endpoint=body.gallery_ephemeral_endpoint,
            gallery_ephemeral_public_endpoint=body.gallery_ephemeral_public_endpoint,
            gallery_ephemeral_region=body.gallery_ephemeral_region,
            gallery_ephemeral_access_key=body.gallery_ephemeral_access_key,
            gallery_ephemeral_secret_key=body.gallery_ephemeral_secret_key,
            gallery_import_image=body.gallery_import_image,
            gallery_import_image_pull_policy=body.gallery_import_image_pull_policy,
            gallery_import_cpu_request=body.gallery_import_cpu_request,
            gallery_import_cpu_limit=body.gallery_import_cpu_limit,
            gallery_import_memory_request=body.gallery_import_memory_request,
            gallery_import_memory_limit=body.gallery_import_memory_limit,
            gallery_import_ttl_seconds=body.gallery_import_ttl_seconds,
            gallery_import_pod_template_yaml=body.gallery_import_pod_template_yaml,
            gallery_import_script=body.gallery_import_script,
            gallery_import_keep_overlay_command=body.gallery_import_keep_overlay_command,
            gallery_ctr_image=body.gallery_ctr_image,
            gallery_ctr_image_pull_policy=body.gallery_ctr_image_pull_policy,
            gallery_vllm_source_image=body.gallery_vllm_source_image,
            gallery_vllm_cpu_source_image=body.gallery_vllm_cpu_source_image,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return schemas.PlatformSettingsResponse(**platform_settings_service.settings_to_response(row))


@router.post(
    "/platform-settings/test-gallery-ephemeral",
    response_model=schemas.PlatformSettingsTestConnectionResponse,
)
def test_gallery_ephemeral_connection(
    request: Request,
    body: schemas.PlatformSettingsTestConnectionRequest,
    db: Session = Depends(get_db),
):
    require_admin(request)
    ok, message = platform_settings_service.test_gallery_ephemeral_connection(
        db,
        bucket=body.gallery_ephemeral_bucket,
        endpoint=body.gallery_ephemeral_endpoint,
        region=body.gallery_ephemeral_region,
        access_key=body.gallery_ephemeral_access_key,
        secret_key=body.gallery_ephemeral_secret_key,
    )
    return schemas.PlatformSettingsTestConnectionResponse(ok=ok, message=message)


# --- Pydantic models ---

class FileContentRequest(BaseModel):
    content: str


class CreateFileRequest(BaseModel):
    filename: str
    content: str = ""


class CreateComponentRequest(BaseModel):
    name: str


class ImageUpdateRequest(BaseModel):
    file: str
    yaml_path: str
    old_tag: str
    new_tag: str


class FileRolloutRequest(BaseModel):
    strategy: Literal["httproute_only", "full_reinstall"]
    confirm: bool = True
    variables: Optional[Dict[str, str]] = None


# --- Component endpoints ---

@router.get("/components")
def get_components():
    """List all components across all catalog directories."""
    try:
        return list_all_components()
    except Exception as e:
        logger.error(f"Error listing components: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/components/{component_type}/{name}/files")
def get_component_files(component_type: str, name: str):
    """List all files in a component directory."""
    try:
        return list_component_files(component_type, name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/components/{component_type}/{name}/files/{filename:path}")
def get_component_file_content(component_type: str, name: str, filename: str):
    """Read the content of a file."""
    try:
        content = read_component_file(component_type, name, filename)
        return {"filename": filename, "content": content}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/components/{component_type}/{name}/files/{filename:path}")
def update_component_file(component_type: str, name: str, filename: str, request: FileContentRequest, _: dict = Depends(require_admin)):
    """Update the content of a file."""
    try:
        write_component_file(component_type, name, filename, request.content)
        return {"success": True, "message": f"File {filename} updated"}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/components/{component_type}/{name}/files/{filename:path}/rollout")
def rollout_component_file_change(
    component_type: str,
    name: str,
    filename: str,
    request: FileRolloutRequest,
    db: Session = Depends(get_db),
    _: dict = Depends(require_admin),
):
    """Trigger rollout for an updated YAML file using explicit strategy."""
    filename_only = filename.split("/")[-1]
    is_yaml = filename_only.endswith(".yaml") or filename_only.endswith(".yml")

    if component_type == "gateway":
        raise HTTPException(status_code=400, detail=f"Unsupported component type for rollout: {component_type}")
    if not is_yaml:
        raise HTTPException(status_code=400, detail="Rollout is supported only for YAML files")
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Rollout requires explicit confirmation")
    if request.strategy == "httproute_only" and filename_only != "httproute.yaml":
        raise HTTPException(status_code=400, detail="httproute_only strategy is only valid for httproute.yaml")

    # Ensure component exists and is currently installed
    try:
        list_component_files(component_type, name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    status = component_service.get_component_status(db, name, component_type)
    if status != "installed":
        raise HTTPException(
            status_code=400,
            detail=f"Component '{name}' is not installed (status: {status}). Install it before rollout.",
        )

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    persisted_variables = component_service.load_persisted_install_variables(db, name)
    effective_variables = {**persisted_variables, **(request.variables or {})}

    started = installation_service.start_installation(
        db=db,
        component_name=name,
        cluster_api_url=cluster_info["api_url"],
        cluster_token=cluster_info["token"],
        variables=effective_variables,
        component_type=component_type,
        allow_reinstall=True,
        reinstall_strategy=request.strategy,
        rollout_filename=filename,
    )

    if not started:
        raise HTTPException(
            status_code=409,
            detail=f"Rollout already in progress or could not be started for '{name}'",
        )

    return {
        "success": True,
        "rollout_started": True,
        "strategy": request.strategy,
        "filename": filename,
        "message": f"Rollout started for {name} using strategy '{request.strategy}'",
    }


@router.post("/components/{component_type}/{name}/files")
async def create_file(
    component_type: str,
    name: str,
    file: UploadFile = File(...),
    filename: str = Form(None),
    _: dict = Depends(require_admin),
):
    """Upload a file to a component directory. Supports both text and binary files."""
    try:
        target_filename = filename or file.filename
        if not target_filename:
            raise ValueError("No filename provided")

        file_bytes = await file.read()
        upload_component_file(component_type, name, target_filename, file_bytes)
        return {"success": True, "message": f"File {target_filename} uploaded"}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/components/{component_type}/{name}/files/{filename:path}")
def delete_file(component_type: str, name: str, filename: str, _: dict = Depends(require_admin)):
    """Delete a file from a component directory."""
    try:
        delete_component_file(component_type, name, filename)
        return {"success": True, "message": f"File {filename} deleted"}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/components/{component_type}")
def create_new_component(component_type: str, request: CreateComponentRequest, _: dict = Depends(require_admin)):
    """Create a new component with skeleton pipeline.yaml."""
    try:
        result = create_component(component_type, request.name)
        return result
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/components/{component_type}/{name}")
def delete_existing_component(component_type: str, name: str, _: dict = Depends(require_admin)):
    """Delete an entire component directory."""
    try:
        delete_component(component_type, name)
        return {"success": True, "message": f"Component {name} deleted from {component_type}"}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- Image management endpoints ---

@router.get("/components/{component_type}/{name}/images")
def get_component_images(component_type: str, name: str):
    """Scan YAML files for image references."""
    try:
        return scan_component_images(component_type, name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/images/push")
async def push_image(
    file: UploadFile = File(...),
    repository: str = Form(...),
    tag: str = Form(...),
    _: dict = Depends(require_admin),
):
    """Upload a docker image tar and push it to the Zot registry via skopeo."""
    tmp_path = None
    try:
        # Save uploaded tar to temp file
        suffix = ".tar"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
            while True:
                chunk = await file.read(1024 * 1024)  # 1MB chunks
                if not chunk:
                    break
                tmp.write(chunk)

        result = await push_image_to_registry(tmp_path, repository, tag)
        if not result["success"]:
            raise HTTPException(status_code=500, detail=result["error"])
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error pushing image: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@router.post("/components/{component_type}/{name}/images/preview-update")
def preview_update(component_type: str, name: str, request: ImageUpdateRequest, _: dict = Depends(require_admin)):
    """Preview a tag change in a YAML file (returns diff)."""
    try:
        return preview_image_update(
            component_type, name,
            request.file, request.yaml_path,
            request.old_tag, request.new_tag,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/components/{component_type}/{name}/images/apply-update")
def apply_update(component_type: str, name: str, request: ImageUpdateRequest, _: dict = Depends(require_admin)):
    """Apply a tag change to a YAML file."""
    try:
        return apply_image_update(
            component_type, name,
            request.file, request.yaml_path,
            request.old_tag, request.new_tag,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
