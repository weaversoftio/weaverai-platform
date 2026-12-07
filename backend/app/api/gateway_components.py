from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Optional
import logging
from app import schemas, models
from app.database import get_db
from app.services import app_history_service, component_service, installation_service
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

router = APIRouter(prefix="/api/gateway/components", tags=["gateway-components"])
logger = logging.getLogger(__name__)

# Component type configuration
COMPONENT_TYPE = "gateway"
DISCOVER_FUNC = component_service.discover_gateway_components
GET_INFO_FUNC = component_service.get_gateway_component_info
GET_VARIABLES_FUNC = component_service.get_gateway_component_variables


@router.get("", response_model=List[schemas.ComponentResponse])
def get_gateway_components(db: Session = Depends(get_db)):
    """Get all available gateway components."""
    return get_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC,
        get_info_func=GET_INFO_FUNC,
        get_variables_func=GET_VARIABLES_FUNC,
    )


@router.get("/installed", response_model=List[schemas.ComponentResponse])
def get_installed_gateway_components(db: Session = Depends(get_db)):
    """Get all installed gateway components."""
    return get_installed_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC,
    )


@router.get("/{name}/status", response_model=schemas.ComponentResponse)
def get_gateway_component_status(name: str, db: Session = Depends(get_db)):
    """Get status of a specific gateway component."""
    return get_component_status_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
    )


@router.get("/{name}/variables", response_model=schemas.ComponentVariablesResponse)
def get_gateway_component_variables(name: str, db: Session = Depends(get_db)):
    """Get required variables for a gateway component installation."""
    return get_component_variables_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        db=db,
    )


@router.get("/{name}/catalog-httproutes", response_model=schemas.CatalogHttpRoutesResponse)
def get_gateway_catalog_httproutes(name: str):
    return get_catalog_httproutes_helper(name, COMPONENT_TYPE)


@router.post("/{name}/install", response_model=schemas.InstallationStartResponse)
def install_gateway_component(
    name: str,
    install_request: schemas.ComponentInstallRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Start installation of a gateway component in background."""
    return install_component_helper(
        name=name,
        install_request=install_request,
        db=db,
        component_type=COMPONENT_TYPE,
        actor=app_history_service.actor_from_request(request), kind="gateway",
    )


@router.post("/{name}/claim", response_model=schemas.ComponentResponse)
def claim_component(name: str, body: schemas.ComponentClaimRequest, db: Session = Depends(get_db)):
    return claim_component_helper(name=name, body=body, db=db, component_type=COMPONENT_TYPE)


@router.post("/{name}/clear-installation-state")
def clear_installation_state(
    name: str,
    db: Session = Depends(get_db),
):
    """Clear installation state from database (for when resources are already cleaned up)."""
    return clear_installation_state_helper(
        name=name,
        db=db,
    )


@router.post("/{name}/uninstall", response_model=schemas.ComponentInstallResult)
def uninstall_gateway_component(
    name: str,
    request: Request,
    variables: Optional[dict] = None,
    db: Session = Depends(get_db),
):
    """Uninstall a gateway component."""
    return uninstall_component_helper(
        name=name,
        variables=variables,
        db=db,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        actor=app_history_service.actor_from_request(request), kind="gateway",
    )


@router.get("/{name}/deployment", response_model=schemas.ComponentDeploymentInfo)
def get_gateway_component_deployment(
    name: str,
    namespace: Optional[str] = Query(None, description="Namespace to search in"),
    db: Session = Depends(get_db),
):
    """Get deployment information for a gateway component including pod status."""
    return get_component_deployment_helper(
        name=name,
        namespace=namespace,
        db=db,
    )


@router.get("/{name}/installation-logs")
def get_gateway_component_installation_logs(name: str, db: Session = Depends(get_db)):
    """Get installation and uninstall logs for a gateway component."""
    return get_installation_logs_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE,
    )


@router.get("/{name}/pods/{pod_name}/diagnosis")
def get_gateway_component_pod_diagnosis(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Why the pod is not ready: conditions, container states and recent events."""
    return get_pod_diagnosis_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.get("/{name}/pods/{pod_name}/logs")
def get_gateway_component_pod_logs(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    tail_lines: Optional[int] = Query(100, description="Number of lines to retrieve"),
    db: Session = Depends(get_db),
):
    """Get logs from a pod."""
    return get_pod_logs_helper(
        name=name,
        pod_name=pod_name,
        namespace=namespace,
        tail_lines=tail_lines,
        db=db,
    )


@router.get("/{name}/pods/{pod_name}/describe")
def get_gateway_component_pod_describe(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Get describe output from a pod."""
    return get_pod_describe_helper(
        name=name,
        pod_name=pod_name,
        namespace=namespace,
        db=db,
    )


@router.delete("/{name}/pods/{pod_name}")
def delete_gateway_component_pod(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Delete a pod."""
    return delete_pod_helper(
        name=name,
        pod_name=pod_name,
        namespace=namespace,
        db=db,
    )


@router.post("/{name}/restart")
def restart_gateway_component(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Restart a gateway component by performing rolling restart."""
    return restart_component_helper(
        name=name,
        db=db,
        actor=app_history_service.actor_from_request(request), kind="gateway",
    )


@router.get("/{name}/logo")
def get_gateway_component_logo(name: str):
    """Get logo file for a gateway component."""
    return get_component_logo_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
    )


def _build_gateway_ui_url(component, request: Request):
    """Build {url, hostname, protocol} for a gateway component."""
    request_protocol = (request.headers.get("X-Forwarded-Proto") or "").lower()
    request_url_scheme = str(getattr(request.url, "scheme", "http")).lower()
    origin_header = request.headers.get("Origin", "")
    client_is_https = (
        origin_header.startswith("https://")
        or request_protocol == "https"
        or request_url_scheme == "https"
    )
    protocol = "https" if client_is_https else "http"
    url = f"{protocol}://{component.httproute_hostname}"
    return {"url": url, "hostname": component.httproute_hostname, "protocol": protocol}


@router.get("/{name}/services", response_model=schemas.ComponentServicesResponse)
def get_gateway_component_services(name: str, db: Session = Depends(get_db)):
    """Get list of Services created by the Helm release for a gateway component."""
    from app.services.httproute_service import list_helm_release_services

    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)
    if not component:
        raise HTTPException(status_code=404, detail=f"Gateway component '{name}' not found")
    if not component.namespace:
        raise HTTPException(status_code=400, detail=f"Gateway component '{name}' is not installed or namespace is unknown")

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    try:
        component_vars = GET_VARIABLES_FUNC(name)
        pipeline_vars = component_vars.get("pipeline_vars", {})
        release_def = pipeline_vars.get("RELEASE_NAME")
        if isinstance(release_def, dict) and "default" in release_def:
            release_name = release_def["default"]
        elif isinstance(release_def, str):
            release_name = release_def
        else:
            release_name = name.lower()
    except Exception:
        release_name = name.lower()

    services = list_helm_release_services(
        namespace=component.namespace,
        release_name=release_name,
        cluster_api_url=cluster_info["api_url"],
        cluster_token=cluster_info["token"],
    )

    service_infos = []
    for svc in services:
        ports = [schemas.ServicePortInfo(**port) for port in svc.get("ports", [])]
        service_infos.append(
            schemas.ServiceInfo(
                name=svc["name"],
                ports=ports,
                labels=svc.get("labels"),
            )
        )

    return schemas.ComponentServicesResponse(services=service_infos)


@router.post("/{name}/httproute", response_model=schemas.CreateHttpRouteResponse)
def create_gateway_component_httproute(name: str):
    raise HTTPException(
        status_code=410,
        detail="Programmatic HTTPRoute creation is removed. Use install pipeline YAML and choose the main UI route when installing.",
    )


@router.get("/{name}/url")
def get_gateway_component_url(name: str, request: Request, db: Session = Depends(get_db)):
    """Get URL for a gateway component UI (from HTTPRoute)."""
    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)
    if not component:
        raise HTTPException(status_code=404, detail=f"Gateway component '{name}' not found")
    if not component.httproute_hostname:
        raise HTTPException(status_code=404, detail=f"Gateway component '{name}' does not have an HTTPRoute")
    return _build_gateway_ui_url(component, request)


@router.post("/{name}/ensure-httproute")
def ensure_gateway_component_httproute(name: str, request: Request, db: Session = Depends(get_db)):
    """Read HTTPRoute hostname from cluster (pipeline-applied routes only)."""
    return ensure_httproute_read_only_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        request=request,
        db=db,
        get_variables_func=GET_VARIABLES_FUNC,
        build_ui_url=lambda c, req: _build_gateway_ui_url(c, req),
    )


@router.put("/{name}/values")
def update_gateway_component_values(
    name: str,
    request: schemas.UpdateValuesRequest,
    auto_rollout: bool = Query(True, description="Automatically trigger rollout after saving values"),
    db: Session = Depends(get_db),
):
    """Update values.yaml file for a gateway component."""
    import yaml

    from app.catalog_paths import get_catalog_root

    component_dir = get_catalog_root() / "gateway" / name
    if not component_dir.exists():
        raise HTTPException(status_code=404, detail=f"Gateway component '{name}' not found")

    values_file = component_dir / "values.yaml"

    try:
        yaml.safe_load(request.values_yaml)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(e)}")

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
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating values.yaml: {str(e)}")


@router.put("/{name}/credentials-url", response_model=schemas.CredentialsUrlResponse)
def set_gateway_component_credentials_url(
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
