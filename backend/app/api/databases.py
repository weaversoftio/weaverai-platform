from app.k8s_tls import K8S_VERIFY_SSL
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Optional
import logging
from app import schemas, models
from app.database import get_db
from app.services import app_history_service, component_service, installation_service
from app.services.cluster_service import get_current_cluster_info

logger = logging.getLogger(__name__)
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

router = APIRouter(prefix="/api/databases", tags=["databases"])

# Component type configuration
COMPONENT_TYPE = "databases-catalog"
DISCOVER_FUNC = component_service.discover_databases_catalog_components
GET_INFO_FUNC = component_service.get_databases_catalog_component_info
GET_VARIABLES_FUNC = component_service.get_databases_catalog_component_variables


@router.get("", response_model=List[schemas.ComponentResponse])
def get_databases(db: Session = Depends(get_db)):
    """Get all available databases"""
    return get_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC,
        get_info_func=GET_INFO_FUNC,
        get_variables_func=GET_VARIABLES_FUNC
    )


@router.get("/installed", response_model=List[schemas.ComponentResponse])
def get_installed_databases(db: Session = Depends(get_db)):
    """Get all installed databases"""
    return get_installed_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC
    )


@router.get("/with-ui", response_model=List[schemas.ComponentResponse])
def get_databases_with_ui(db: Session = Depends(get_db)):
    """Get databases that are installed AND have has_ui: true (for sidebar display)"""
    from app.services.cluster_service import get_current_cluster_info
    from kubernetes import client
    from app.services import component_service
    
    # Discover all databases
    all_components = DISCOVER_FUNC()
    
    # Get cluster info for installation status check
    cluster_info = get_current_cluster_info(db)
    api_client = None
    
    if cluster_info:
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_info["api_url"].rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_info["token"]
        configuration.verify_ssl = K8S_VERIFY_SSL
        api_client = client.ApiClient(configuration)
    
    # Get all database records for components
    db_components = {}
    for comp_row in db.query(models.InfrastructureComponent).all():
        db_components[comp_row.name] = comp_row

    result = []
    for comp_info in all_components:
        comp_name = comp_info["name"]
        db_comp = db_components.get(comp_name)
        
        # Check installation status
        is_installed = False
        if api_client:
            try:
                is_installed = component_service.check_databases_catalog_component_installed(api_client, comp_name)
            except Exception as e:
                logger.warning(f"Error checking installation status for {comp_name}: {str(e)}")
        
        # Only include if installed
        if not is_installed:
            continue
        
        # Get status from database or component service
        try:
            status = component_service.get_component_status(db, comp_name, COMPONENT_TYPE) or "available"
        except Exception as e:
            status = "available"
        
        # Only include if status is installed or completed
        if status not in ["installed"] and (not db_comp or db_comp.installation_state != "completed"):
            continue
        
        # Get HTTPRoute hostname if exists
        httproute_hostname = None
        if db_comp and db_comp.httproute_hostname:
            httproute_hostname = db_comp.httproute_hostname
        
        # Get has_ui from component variables - MUST be true to include
        has_ui = False
        try:
            component_vars = GET_VARIABLES_FUNC(comp_name)
            has_ui = component_vars.get("has_ui", False)
        except Exception as e:
            logger.warning(f"Error getting has_ui for {comp_name}: {str(e)}")
            has_ui = False
        
        # Only include if has_ui is true
        if not has_ui:
            continue
        
        result.append(schemas.ComponentResponse(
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
            httproute_hostname=httproute_hostname,
            ui_httproute_name=db_comp.ui_httproute_name if db_comp else None,
            main_ui_route=db_comp.ui_httproute_name if db_comp else None,
            has_ui=has_ui
        ))
    
    return result


@router.get("/{name}/status", response_model=schemas.ComponentResponse)
def get_database_status(name: str, db: Session = Depends(get_db)):
    """Get status of a specific database"""
    return get_component_status_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC
    )


@router.get("/{name}/variables", response_model=schemas.ComponentVariablesResponse)
def get_database_variables(name: str, db: Session = Depends(get_db)):
    """Get required variables for a database installation"""
    return get_component_variables_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        db=db,
    )


@router.get("/{name}/catalog-httproutes", response_model=schemas.CatalogHttpRoutesResponse)
def get_database_catalog_httproutes(name: str):
    return get_catalog_httproutes_helper(name, COMPONENT_TYPE)


@router.post("/{name}/install", response_model=schemas.InstallationStartResponse)
def install_database(
    name: str,
    install_request: schemas.ComponentInstallRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Start installation of a database in background"""
    return install_component_helper(
        name=name,
        install_request=install_request,
        db=db,
        component_type=COMPONENT_TYPE,
        actor=app_history_service.actor_from_request(request), kind="database",
    )


@router.post("/{name}/claim", response_model=schemas.ComponentResponse)
def claim_component(name: str, body: schemas.ComponentClaimRequest, db: Session = Depends(get_db)):
    return claim_component_helper(name=name, body=body, db=db, component_type=COMPONENT_TYPE)


@router.post("/{name}/clear-installation-state")
def clear_installation_state(
    name: str,
    db: Session = Depends(get_db),
):
    """Clear installation state from database (for when cluster resources are already cleaned up)"""
    return clear_installation_state_helper(
        name=name,
        db=db
    )


@router.post("/{name}/uninstall", response_model=schemas.ComponentInstallResult)
def uninstall_database(
    name: str,
    request: Request,
    variables: Optional[dict] = None,
    db: Session = Depends(get_db),
):
    """Uninstall a database"""
    return uninstall_component_helper(
        name=name,
        variables=variables,
        db=db,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        actor=app_history_service.actor_from_request(request), kind="database",
    )


@router.get("/{name}/deployment", response_model=schemas.ComponentDeploymentInfo)
def get_database_deployment(
    name: str,
    namespace: Optional[str] = Query(None, description="Namespace to search in"),
    db: Session = Depends(get_db),
):
    """Get deployment information for a database including pod status"""
    return get_component_deployment_helper(
        name=name,
        namespace=namespace,
        db=db
    )


@router.get("/{name}/installation-logs")
def get_database_installation_logs(name: str, db: Session = Depends(get_db)):
    """Get installation and uninstall logs for a database"""
    return get_installation_logs_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE
    )


@router.get("/{name}/pods/{pod_name}/diagnosis")
def get_database_pod_diagnosis(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Why the pod is not ready: conditions, container states and recent events."""
    return get_pod_diagnosis_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.get("/{name}/pods/{pod_name}/logs")
def get_database_pod_logs(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    tail_lines: Optional[int] = Query(100, description="Number of lines to retrieve"),
    db: Session = Depends(get_db),
):
    """Get logs from a pod"""
    return get_pod_logs_helper(
        name=name,
        pod_name=pod_name,
        namespace=namespace,
        tail_lines=tail_lines,
        db=db
    )


@router.get("/{name}/pods/{pod_name}/describe")
def get_database_pod_describe(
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
        db=db
    )


@router.delete("/{name}/pods/{pod_name}")
def delete_database_pod(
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
        db=db
    )


@router.post("/{name}/restart")
def restart_database(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Restart a database by performing rolling restart of its deployments/statefulsets"""
    return restart_component_helper(
        name=name,
        db=db,
        actor=app_history_service.actor_from_request(request), kind="database",
    )


@router.get("/{name}/logo")
def get_database_logo(name: str):
    """Get logo file for a database"""
    return get_component_logo_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC
    )


@router.put("/{name}/values")
def update_database_values(
    name: str,
    request: schemas.UpdateValuesRequest,
    auto_rollout: bool = Query(True, description="Automatically trigger rollout after saving values"),
    db: Session = Depends(get_db),
):
    """Update values.yaml file for a database"""
    import yaml
    import logging
    
    logger = logging.getLogger(__name__)
    
    # Get component directory from generic component registry
    database_dir = component_service.resolve_component_dir(name, COMPONENT_TYPE)
    
    if not database_dir or not database_dir.exists():
        raise HTTPException(status_code=404, detail=f"Database '{name}' not found")
    
    values_file = database_dir / "values.yaml"
    
    # Validate YAML syntax
    try:
        yaml.safe_load(request.values_yaml)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(e)}")
    
    # Write values.yaml file
    try:
        with open(values_file, 'w') as f:
            f.write(request.values_yaml)
        logger.info(f"Updated values.yaml for database {name}")

        rollout_started = False
        rollout_message = "Auto rollout disabled"

        if auto_rollout:
            cluster_info = get_current_cluster_info(db)
            if not cluster_info:
                rollout_message = "Values saved. Rollout skipped: no cluster connected"
            else:
                status = component_service.get_component_status(db, name, COMPONENT_TYPE)
                if status != "installed":
                    rollout_message = f"Values saved. Rollout skipped: database status is '{status}'"
                else:
                    started = installation_service.start_installation(
                        db=db,
                        component_name=name,
                        cluster_api_url=cluster_info["api_url"],
                        cluster_token=cluster_info["token"],
                        variables={"values_yaml": request.values_yaml},
                        component_type=COMPONENT_TYPE,
                        allow_reinstall=True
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
            "rollout_started": rollout_started
        }
    except Exception as e:
        logger.error(f"Error updating values.yaml for {name}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error updating values.yaml: {str(e)}")


def _build_database_ui_url(component, request: Request, db: Session):
    """Build {url, hostname, protocol} for a database component that has httproute_hostname set."""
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


@router.get("/{name}/url")
def get_database_url(name: str, request: Request, db: Session = Depends(get_db)):
    """Get URL for a database's UI (from HTTPRoute)."""
    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)
    if not component:
        raise HTTPException(status_code=404, detail=f"Database '{name}' not found")
    if not component.httproute_hostname:
        raise HTTPException(status_code=404, detail=f"Database '{name}' does not have an HTTPRoute")
    return _build_database_ui_url(component, request, db)


@router.post("/{name}/ensure-httproute")
def ensure_database_httproute(name: str, request: Request, db: Session = Depends(get_db)):
    """Read HTTPRoute hostname from cluster (pipeline-applied routes only)."""
    return ensure_httproute_read_only_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        request=request,
        db=db,
        get_variables_func=GET_VARIABLES_FUNC,
        build_ui_url=lambda c, req: _build_database_ui_url(c, req, db),
    )


@router.put("/{name}/credentials-url", response_model=schemas.CredentialsUrlResponse)
def set_database_credentials_url(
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
