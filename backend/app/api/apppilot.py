"""AppPilot API: agent-facing lifecycle for custom catalog apps under
``Installation/apps/custom/``. Gated behind APPPILOT_FLAG; accessible to
``admin`` and ``apppilot`` roles only (router-level dependency, plus
authz_middleware's ``/api/apppilot`` allowlist for the apppilot role).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import models, schemas
from app.api.component_helpers import (
    clear_installation_state_helper,
    get_component_deployment_helper,
    get_component_status_helper,
    get_installation_logs_helper,
    get_pod_logs_helper,
    install_component_helper,
    uninstall_component_helper,
)
from app.catalog_paths import get_catalog_root
from app.database import get_db
from app.services import app_catalog, app_history_service, component_service, installation_service
from app.services.mcp_catalog import validate_name

logger = logging.getLogger(__name__)

_ALLOWED_INSTALL_VARS = frozenset({"IMAGE_TAG", "IMAGE_REPOSITORY", "HTTPROUTE_HOSTNAME"})


def require_admin_or_apppilot(request: Request) -> None:
    role = getattr(request.state, "role", None)
    if role not in ("admin", "apppilot"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin or AppPilot privileges required",
        )


router = APIRouter(
    prefix="/api/apppilot",
    tags=["apppilot"],
    dependencies=[Depends(require_admin_or_apppilot)],
)


class ScaffoldBody(BaseModel):
    port: int = 8080
    image_repository: Optional[str] = None
    hostname: Optional[str] = None


class ScaffoldResponse(BaseModel):
    name: str
    category: str
    entry_dir: str
    httproute_hostname: str
    image_repository: str


class AppListItem(BaseModel):
    name: str
    category: str = app_catalog.DEFAULT_CATEGORY
    installation_state: Optional[str] = None
    status: Optional[str] = None


class DeleteAppResponse(BaseModel):
    name: str
    deleted: bool = True


def _require_custom_app(name: str) -> None:
    try:
        validate_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        app_catalog.read_pipeline(name, category=app_catalog.DEFAULT_CATEGORY)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="not a custom app") from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _default_registry(db: Session) -> str:
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()  # noqa: E712
    if cluster and cluster.default_image_registry:
        return cluster.default_image_registry
    return app_catalog.DEFAULT_REGISTRY_HOST


def _harden_install_variables(
    db: Session,
    variables: dict | None,
    image_repository_required: bool = False,
) -> dict:
    """Force NAMESPACE=apps; allow only IMAGE_TAG / IMAGE_REPOSITORY / HTTPROUTE_HOSTNAME."""
    incoming = dict(variables or {})
    # NAMESPACE may be present from callers; drop it and force below. Any other
    # key outside the allowlist is rejected.
    for key in incoming:
        if key == "NAMESPACE":
            continue
        if key not in _ALLOWED_INSTALL_VARS:
            raise HTTPException(
                status_code=400,
                detail=f"variable {key!r} is not allowed; only "
                f"{sorted(_ALLOWED_INSTALL_VARS)} (NAMESPACE is always forced to 'apps')",
            )

    out: dict[str, Any] = {k: incoming[k] for k in _ALLOWED_INSTALL_VARS if k in incoming}

    registry = _default_registry(db)
    prefix = f"{registry}/apps/"
    if image_repository_required or "IMAGE_REPOSITORY" in out:
        repo = out.get("IMAGE_REPOSITORY")
        if not isinstance(repo, str) or not repo.startswith(prefix):
            raise HTTPException(
                status_code=400,
                detail=f"IMAGE_REPOSITORY must start with {prefix!r}",
            )

    out["NAMESPACE"] = app_catalog.DEFAULT_NAMESPACE
    return out


@router.get("/apps", response_model=list[AppListItem])
def list_apps(db: Session = Depends(get_db)) -> list[AppListItem]:
    custom_root = get_catalog_root() / app_catalog.DEFAULT_CATEGORY
    rows = {
        c.name: c
        for c in db.query(models.InfrastructureComponent).all()
    }
    items: list[AppListItem] = []
    if custom_root.is_dir():
        for entry in sorted(custom_root.iterdir()):
            if not entry.is_dir() or not (entry / "pipeline.yaml").exists():
                continue
            # Skip category metadata files mistaken for dirs (category.yaml is a file).
            name = entry.name
            try:
                validate_name(name)
            except ValueError:
                continue
            row = rows.get(name)
            items.append(
                AppListItem(
                    name=name,
                    category=app_catalog.DEFAULT_CATEGORY,
                    installation_state=row.installation_state if row else None,
                    status=row.status if row else None,
                )
            )
    return items


@router.post("/apps/{name}/scaffold", response_model=ScaffoldResponse)
def scaffold_app(
    name: str,
    body: Optional[ScaffoldBody] = None,
    db: Session = Depends(get_db),
) -> ScaffoldResponse:
    body = body or ScaffoldBody()
    registry_host = _default_registry(db)
    try:
        entry_dir = app_catalog.write_catalog_entry(
            name,
            category=app_catalog.DEFAULT_CATEGORY,
            port=body.port,
            image_repository=body.image_repository,
            hostname=body.hostname,
            registry_host=registry_host,
        )
        pipeline = app_catalog.read_pipeline(name, category=app_catalog.DEFAULT_CATEGORY)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=f"apppilot catalog not ready: {e}") from e

    v = pipeline["vars"]
    return ScaffoldResponse(
        name=name,
        category=app_catalog.DEFAULT_CATEGORY,
        entry_dir=str(entry_dir),
        httproute_hostname=v["HTTPROUTE_HOSTNAME"]["default"],
        image_repository=v["IMAGE_REPOSITORY"]["default"],
    )


@router.post("/apps/{name}/clear-installation-state")
def clear_installation_state(name: str, db: Session = Depends(get_db)):
    _require_custom_app(name)
    return clear_installation_state_helper(name, db)


@router.post("/apps/{name}/install", response_model=schemas.InstallationStartResponse)
def install_app(
    name: str,
    install_request: schemas.ComponentInstallRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_custom_app(name)
    hardened = _harden_install_variables(db, install_request.variables)
    install_request.variables = hardened
    return install_component_helper(
        name=name,
        install_request=install_request,
        db=db,
        component_type="components",
        actor=app_history_service.actor_from_request(request),
        kind="custom",
    )


@router.get("/apps/{name}/installation-status")
def installation_status(name: str, db: Session = Depends(get_db)):
    _require_custom_app(name)
    status_payload = installation_service.get_installation_status(db, name)
    if status_payload is None:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    return status_payload


@router.get("/apps/{name}/installation-logs")
def installation_logs(name: str, db: Session = Depends(get_db)):
    _require_custom_app(name)
    return get_installation_logs_helper(name=name, db=db, component_type="components")


@router.post("/apps/{name}/uninstall", response_model=schemas.ComponentInstallResult)
def uninstall_app(
    name: str,
    request: Request,
    variables: Optional[dict] = None,
    db: Session = Depends(get_db),
):
    _require_custom_app(name)
    vars_out = dict(variables or {})
    vars_out["NAMESPACE"] = app_catalog.DEFAULT_NAMESPACE
    return uninstall_component_helper(
        name=name,
        variables=vars_out,
        db=db,
        component_type="components",
        get_variables_func=lambda n: component_service.get_component_variables_by_type(n, "components"),
        actor=app_history_service.actor_from_request(request),
        kind="custom",
    )


@router.delete("/apps/{name}", response_model=DeleteAppResponse)
def delete_app(
    name: str,
    request: Request,
    variables: Optional[dict] = None,
    db: Session = Depends(get_db),
):
    _require_custom_app(name)
    vars_out = dict(variables or {})
    vars_out["NAMESPACE"] = app_catalog.DEFAULT_NAMESPACE
    try:
        uninstall_component_helper(
            name=name,
            variables=vars_out,
            db=db,
            component_type="components",
            get_variables_func=lambda n: component_service.get_component_variables_by_type(
                n, "components"
            ),
            actor=app_history_service.actor_from_request(request),
            kind="custom",
        )
    except HTTPException as e:
        if e.status_code not in (400, 404):
            raise
        logger.info("apppilot delete: uninstall skipped for %s (%s)", name, e.detail)
    app_catalog.delete_catalog_entry(name, app_catalog.DEFAULT_CATEGORY)
    return DeleteAppResponse(name=name, deleted=True)


@router.get("/apps/{name}/status", response_model=schemas.ComponentResponse)
def app_status(name: str, db: Session = Depends(get_db)):
    _require_custom_app(name)
    return get_component_status_helper(
        name,
        db,
        "components",
        get_info_func=component_service.get_generic_component_info,
    )


@router.get("/apps/{name}/logs")
def app_logs(
    name: str,
    tail_lines: int = Query(200, description="Number of log lines to retrieve"),
    db: Session = Depends(get_db),
):
    _require_custom_app(name)
    deployment = get_component_deployment_helper(name=name, namespace="apps", db=db)
    pods = deployment.pods or []
    if not pods:
        return {"error": "no pods found"}
    pod_name = pods[0].name
    return get_pod_logs_helper(
        name=name,
        pod_name=pod_name,
        namespace="apps",
        tail_lines=tail_lines,
        db=db,
    )
