from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Optional
import logging
import yaml

from app import schemas, models
from app.database import get_db
from app.services import app_history_service, app_health, component_service, installation_service
from app.services.cluster_service import get_current_cluster_info
from app.api.component_helpers import (
    set_credentials_url_helper,
    get_components_helper,
    get_installed_components_helper,
    get_component_status_helper,
    get_component_variables_helper,
    get_catalog_httproutes_helper,
    ensure_httproute_read_only_helper,
    install_component_helper,
    claim_component_helper,
    clear_installation_state_helper,
    uninstall_component_helper,
    get_component_deployment_helper,
    get_installation_logs_helper,
    get_pod_logs_helper,
    get_pod_diagnosis_helper,
    get_pod_describe_helper,
    delete_pod_helper,
    get_component_logo_helper,
    restart_component_helper,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/components", tags=["components"])

COMPONENT_TYPE = "components"
DISCOVER_FUNC = component_service.discover_generic_components
GET_INFO_FUNC = component_service.get_generic_component_info
GET_VARIABLES_FUNC = component_service.get_component_variables_by_type


@router.get("", response_model=List[schemas.ComponentResponse])
def get_components(category: Optional[str] = None, db: Session = Depends(get_db)):
    discover_func = DISCOVER_FUNC
    if category is not None:
        # Scope discovery (and so the per-component status/DB/variables work) to one
        # catalog category folder. Only exact category keys qualify: aliases such as
        # "components"/"all" would widen the set, so they yield an empty list.
        key = category.strip().lower()
        if key in component_service.get_component_category_dirs():
            discover_func = lambda: component_service.discover_components(key)
        else:
            discover_func = lambda: []
    return get_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=discover_func,
        get_info_func=GET_INFO_FUNC,
        get_variables_func=lambda name: GET_VARIABLES_FUNC(name, COMPONENT_TYPE),
    )


@router.get("/installed", response_model=List[schemas.ComponentResponse])
def get_installed_components(db: Session = Depends(get_db)):
    return get_installed_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC,
    )


@router.get("/with-ui", response_model=List[schemas.ComponentResponse])
def get_components_with_ui(db: Session = Depends(get_db)):
    from kubernetes import client

    all_components = DISCOVER_FUNC()
    cluster_info = get_current_cluster_info(db)
    api_client = None

    if cluster_info:
        configuration = client.Configuration()
        configuration.host = cluster_info["api_url"].rstrip("/")
        configuration.api_key_prefix["authorization"] = "Bearer"
        configuration.api_key["authorization"] = cluster_info["token"]
        configuration.verify_ssl = False
        api_client = client.ApiClient(configuration)

    db_components = {comp.name: comp for comp in db.query(models.InfrastructureComponent).all()}

    result: List[schemas.ComponentResponse] = []
    for comp_info in all_components:
        comp_name = comp_info["name"]
        db_comp = db_components.get(comp_name)

        is_installed = False
        if api_client:
            try:
                is_installed = component_service.check_component_installed_by_type(
                    api_client, comp_name, COMPONENT_TYPE, db=db
                )
            except Exception as exc:
                logger.warning("Error checking installation status for %s: %s", comp_name, exc)

        if not is_installed:
            continue

        try:
            status = component_service.get_component_status(db, comp_name, COMPONENT_TYPE) or "available"
        except Exception:
            status = "available"

        try:
            component_vars = GET_VARIABLES_FUNC(comp_name, COMPONENT_TYPE)
            has_ui = component_vars.get("has_ui", False)
        except Exception as exc:
            logger.warning("Error getting has_ui for %s: %s", comp_name, exc)
            has_ui = False

        if not has_ui:
            continue

        result.append(
            schemas.ComponentResponse(
                name=comp_name,
                category=comp_info.get("category"),
                app_name=comp_info.get("app_name"),
                version=comp_info.get("version"),
                description=comp_info.get("description"),
                logo=comp_info.get("logo"),
                status=status,
                installed_at=db_comp.installed_at if db_comp else None,
                created_at=db_comp.created_at if db_comp else None,
                installation_state=db_comp.installation_state if db_comp else None,
                installation_progress=db_comp.installation_progress if db_comp else None,
                namespace=db_comp.namespace if db_comp else None,
                httproute_hostname=db_comp.httproute_hostname if db_comp else None,
                ui_httproute_name=db_comp.ui_httproute_name if db_comp else None,
                main_ui_route=db_comp.ui_httproute_name if db_comp else None,
                has_ui=has_ui,
            )
        )

    return result


@router.get("/health-summary")
def components_health_summary(names: str = Query("", description="Comma-separated component names"), db: Session = Depends(get_db)):
    """Pod-based health for many apps in one call (cached ~10 s). Viewer-readable."""
    parsed = app_health.parse_names(names)
    if not parsed:
        return {"apps": {}}
    try:
        return {"apps": app_health.get_health_summary(db, parsed)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{name}/status", response_model=schemas.ComponentResponse)
def get_component_status(name: str, db: Session = Depends(get_db)):
    return get_component_status_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
    )


@router.get("/{name}/variables", response_model=schemas.ComponentVariablesResponse)
def get_component_variables(name: str, db: Session = Depends(get_db)):
    return get_component_variables_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_variables_func=lambda component_name: GET_VARIABLES_FUNC(component_name, COMPONENT_TYPE),
        db=db,
    )


@router.get("/{name}/catalog-httproutes", response_model=schemas.CatalogHttpRoutesResponse)
def get_component_catalog_httproutes(name: str):
    return get_catalog_httproutes_helper(name, COMPONENT_TYPE)


@router.post("/{name}/install", response_model=schemas.InstallationStartResponse)
def install_component(name: str, install_request: schemas.ComponentInstallRequest, request: Request, db: Session = Depends(get_db)):
    return install_component_helper(
        name=name,
        install_request=install_request,
        db=db,
        component_type=COMPONENT_TYPE,
        actor=app_history_service.actor_from_request(request), kind="component",
    )


@router.post("/{name}/claim", response_model=schemas.ComponentResponse)
def claim_component(name: str, body: schemas.ComponentClaimRequest, db: Session = Depends(get_db)):
    return claim_component_helper(name=name, body=body, db=db, component_type=COMPONENT_TYPE)


@router.post("/{name}/clear-installation-state")
def clear_installation_state(name: str, db: Session = Depends(get_db)):
    return clear_installation_state_helper(name=name, db=db)


@router.post("/{name}/uninstall", response_model=schemas.ComponentInstallResult)
def uninstall_component(name: str, request: Request, variables: Optional[dict] = None, db: Session = Depends(get_db)):
    return uninstall_component_helper(
        name=name,
        variables=variables,
        db=db,
        component_type=COMPONENT_TYPE,
        get_variables_func=lambda component_name: GET_VARIABLES_FUNC(component_name, COMPONENT_TYPE),
        actor=app_history_service.actor_from_request(request), kind="component",
    )


@router.get("/{name}/deployment", response_model=schemas.ComponentDeploymentInfo)
def get_component_deployment(
    name: str,
    namespace: Optional[str] = Query(None, description="Namespace to search in"),
    db: Session = Depends(get_db),
):
    return get_component_deployment_helper(name=name, namespace=namespace, db=db)


@router.get("/{name}/installation-logs")
def get_component_installation_logs(name: str, db: Session = Depends(get_db)):
    return get_installation_logs_helper(name=name, db=db, component_type=COMPONENT_TYPE)


@router.get("/{name}/pods/{pod_name}/diagnosis")
def get_component_pod_diagnosis(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Why the pod is not ready: conditions, container states and recent events."""
    return get_pod_diagnosis_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.get("/{name}/pods/{pod_name}/logs")
def get_component_pod_logs(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    tail_lines: Optional[int] = Query(100, description="Number of lines to retrieve"),
    db: Session = Depends(get_db),
):
    return get_pod_logs_helper(
        name=name,
        pod_name=pod_name,
        namespace=namespace,
        tail_lines=tail_lines,
        db=db,
    )


@router.get("/{name}/pods/{pod_name}/describe")
def get_component_pod_describe(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    return get_pod_describe_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.delete("/{name}/pods/{pod_name}")
def delete_component_pod(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    return delete_pod_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.get("/{name}/history", response_model=schemas.AppHistoryResponse)
def get_app_history(
    name: str,
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """Deploy history (install/upgrade/restart/uninstall) for any app kind, newest first.

    Admin-only. ``/api/components`` is on the viewer allow-list, so the role check lives here.
    """
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    events = app_history_service.list_events(db, name, limit)
    return schemas.AppHistoryResponse(
        app_name=name,
        events=[schemas.AppDeployEventResponse.model_validate(e) for e in events],
    )


@router.post("/{name}/restart")
def restart_component(name: str, request: Request, db: Session = Depends(get_db)):
    return restart_component_helper(name=name, db=db,
        actor=app_history_service.actor_from_request(request), kind="component",
    )


@router.put("/{name}/values")
def update_component_values(
    name: str,
    request: schemas.UpdateValuesRequest,
    auto_rollout: bool = Query(True, description="Automatically trigger rollout after saving values"),
    db: Session = Depends(get_db),
):
    component_dir = component_service.resolve_component_dir(name, COMPONENT_TYPE)
    if not component_dir or not component_dir.exists():
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")

    values_file = component_dir / "values.yaml"

    try:
        yaml.safe_load(request.values_yaml)
    except yaml.YAMLError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(exc)}")

    try:
        with open(values_file, "w") as f:
            f.write(request.values_yaml)

        rollout_started = False
        rollout_message = "Auto rollout disabled"

        if auto_rollout:
            cluster_info = get_current_cluster_info(db)
            if not cluster_info:
                rollout_message = "Values saved. Rollout skipped: no cluster connected"
            else:
                status = component_service.get_component_status(db, name, COMPONENT_TYPE)
                if status != "installed":
                    rollout_message = f"Values saved. Rollout skipped: component status is '{status}'"
                else:
                    started = installation_service.start_installation(
                        db=db,
                        component_name=name,
                        cluster_api_url=cluster_info["api_url"],
                        cluster_token=cluster_info["token"],
                        variables={"values_yaml": request.values_yaml},
                        component_type=COMPONENT_TYPE,
                        allow_reinstall=True,
                    )
                    if started:
                        rollout_started = True
                        rollout_message = "Values saved. Auto rollout started in background"
                    else:
                        rollout_message = "Values saved. Rollout already in progress or could not be started"

        return {
            "success": True,
            "message": f"Successfully updated values.yaml for {name}. {rollout_message}",
            "auto_rollout": auto_rollout,
            "rollout_started": rollout_started,
        }
    except Exception as exc:
        logger.error("Error updating values.yaml for %s: %s", name, str(exc), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error updating values.yaml: {str(exc)}")


@router.get("/{name}/logo")
def get_component_logo(name: str, db: Session = Depends(get_db)):
    return get_component_logo_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
        db=db,
    )


def _build_component_ui_url(component, request: Request, db: Session):
    request_protocol = request.headers.get("X-Forwarded-Proto", "").lower()
    request_url_scheme = str(request.url.scheme).lower() if hasattr(request.url, "scheme") else ""
    origin_header = request.headers.get("Origin", "")
    origin_is_https = origin_header.startswith("https://")
    client_is_https = origin_is_https or request_protocol == "https" or request_url_scheme == "https"
    protocol = "https" if client_is_https else "http"
    url = f"{protocol}://{component.httproute_hostname}"
    return {"url": url, "hostname": component.httproute_hostname, "protocol": protocol}


@router.get("/{name}/url")
def get_component_url(name: str, request: Request, db: Session = Depends(get_db)):
    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)
    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    if not component.httproute_hostname:
        raise HTTPException(status_code=404, detail=f"Component '{name}' does not have an HTTPRoute")
    return _build_component_ui_url(component, request, db)


@router.post("/{name}/ensure-httproute")
def ensure_component_httproute(name: str, request: Request, db: Session = Depends(get_db)):
    return ensure_httproute_read_only_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        request=request,
        db=db,
        get_variables_func=lambda n: GET_VARIABLES_FUNC(n, COMPONENT_TYPE),
        build_ui_url=lambda c, req: _build_component_ui_url(c, req, db),
    )


@router.put("/{name}/credentials-url", response_model=schemas.CredentialsUrlResponse)
def set_component_credentials_url(
    name: str,
    body: schemas.CredentialsUrlUpdate,
    db: Session = Depends(get_db),
):
    """Set or clear this app's Credentials (Vaultwarden) link. Admin only."""
    return set_credentials_url_helper(
        name=name,
        body=body,
        db=db,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
    )
