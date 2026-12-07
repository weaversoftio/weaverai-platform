from app.k8s_tls import K8S_VERIFY_SSL
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Optional
import logging
import threading
from app import schemas, models
from app.database import get_db
from app.services import app_history_service, component_service, installation_service
from app.services.cluster_service import get_current_cluster_info
from app.services.platform_settings_service import get_default_namespace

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
    update_main_ui_route_helper,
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

router = APIRouter(prefix="/api/common-bs/components", tags=["common-bs-components"])

# Component type configuration
COMPONENT_TYPE = "common-bs"
DISCOVER_FUNC = component_service.discover_common_bs_components
GET_INFO_FUNC = component_service.get_common_bs_component_info
GET_VARIABLES_FUNC = component_service.get_common_bs_component_variables


@router.get("", response_model=List[schemas.ComponentResponse])
def get_common_bs_components(db: Session = Depends(get_db)):
    """Get all available common-bs components"""
    return get_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC,
        get_info_func=GET_INFO_FUNC,
        get_variables_func=GET_VARIABLES_FUNC
    )


@router.get("/installed", response_model=List[schemas.ComponentResponse])
def get_installed_common_bs_components(db: Session = Depends(get_db)):
    """Get all installed common-bs components"""
    return get_installed_components_helper(
        db=db,
        component_type=COMPONENT_TYPE,
        discover_func=DISCOVER_FUNC
    )


@router.get("/{name}/status", response_model=schemas.ComponentResponse)
def get_common_bs_component_status(name: str, db: Session = Depends(get_db)):
    """Get status of a specific common-bs component"""
    return get_component_status_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC
    )


@router.get("/{name}/variables", response_model=schemas.ComponentVariablesResponse)
def get_common_bs_component_variables(name: str, db: Session = Depends(get_db)):
    """Get required variables for a common-bs component installation"""
    return get_component_variables_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        db=db,
    )


@router.get("/{name}/catalog-httproutes", response_model=schemas.CatalogHttpRoutesResponse)
def get_common_bs_catalog_httproutes(name: str):
    return get_catalog_httproutes_helper(name, COMPONENT_TYPE)


@router.post("/{name}/install", response_model=schemas.InstallationStartResponse)
def install_common_bs_component(
    name: str,
    install_request: schemas.ComponentInstallRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Start installation of a common-bs component in background"""
    return install_component_helper(
        name=name,
        install_request=install_request,
        db=db,
        component_type=COMPONENT_TYPE,
        actor=app_history_service.actor_from_request(request), kind="common-bs",
    )


@router.patch("/{name}/main-ui-route", response_model=schemas.MainUiRouteUpdateResponse)
def update_common_bs_main_ui_route(
    name: str,
    body: schemas.MainUiRouteUpdateRequest,
    db: Session = Depends(get_db),
):
    """Change which HTTPRoute powers the main UI / sidebar iframe (after install)."""
    return update_main_ui_route_helper(
        name=name,
        body=body,
        db=db,
        component_type=COMPONENT_TYPE,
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
def uninstall_common_bs_component(
    name: str,
    request: Request,
    variables: Optional[dict] = None,
    db: Session = Depends(get_db),
):
    """Uninstall a common-bs component"""
    return uninstall_component_helper(
        name=name,
        variables=variables,
        db=db,
        component_type=COMPONENT_TYPE,
        get_variables_func=GET_VARIABLES_FUNC,
        actor=app_history_service.actor_from_request(request), kind="common-bs",
    )


@router.get("/{name}/deployment", response_model=schemas.ComponentDeploymentInfo)
def get_common_bs_component_deployment(
    name: str,
    namespace: Optional[str] = Query(None, description="Namespace to search in"),
    db: Session = Depends(get_db),
):
    """Get deployment information for a common-bs component including pod status"""
    return get_component_deployment_helper(
        name=name,
        namespace=namespace,
        db=db
    )


@router.get("/{name}/installation-logs")
def get_common_bs_installation_logs(name: str, db: Session = Depends(get_db)):
    """Get installation and uninstall logs for a common-bs component"""
    return get_installation_logs_helper(
        name=name,
        db=db,
        component_type=COMPONENT_TYPE
    )


@router.get("/{name}/pods/{pod_name}/diagnosis")
def get_common_bs_component_pod_diagnosis(
    name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    db: Session = Depends(get_db),
):
    """Why the pod is not ready: conditions, container states and recent events."""
    return get_pod_diagnosis_helper(name=name, pod_name=pod_name, namespace=namespace, db=db)


@router.get("/{name}/pods/{pod_name}/logs")
def get_common_bs_pod_logs(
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
def get_common_bs_pod_describe(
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
def delete_common_bs_pod(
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
def restart_common_bs_component(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Restart a common-bs component by performing rolling restart of its deployments/statefulsets"""
    return restart_component_helper(
        name=name,
        db=db,
        actor=app_history_service.actor_from_request(request), kind="common-bs",
    )


@router.put("/{name}/values")
def update_common_bs_component_values(
    name: str,
    request: schemas.UpdateValuesRequest,
    auto_rollout: bool = Query(True, description="Automatically trigger rollout after saving values"),
    db: Session = Depends(get_db),
):
    """Update values.yaml file for a common-bs component"""
    import yaml
    import logging
    
    logger = logging.getLogger(__name__)
    
    # Get component directory from generic component registry
    component_dir = component_service.resolve_component_dir(name, COMPONENT_TYPE)
    
    if not component_dir or not component_dir.exists():
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    
    values_file = component_dir / "values.yaml"
    
    # Validate YAML syntax
    try:
        yaml.safe_load(request.values_yaml)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(e)}")
    
    # Write values.yaml file
    try:
        with open(values_file, 'w') as f:
            f.write(request.values_yaml)
        logger.info(f"Updated values.yaml for component {name}")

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


@router.get("/{name}/logo")
def get_common_bs_component_logo(name: str, db: Session = Depends(get_db)):
    """Get logo file for a common-bs component"""
    return get_component_logo_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        get_info_func=GET_INFO_FUNC,
        db=db,
    )


@router.get("/with-httproute", response_model=List[schemas.ComponentResponse])
def get_common_bs_components_with_httproute(db: Session = Depends(get_db)):
    """Get common-bs components (for sidebar display)"""
    from app.services.cluster_service import get_current_cluster_info
    from kubernetes import client
    from app.services import component_service
    
    # Discover all common-bs components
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
                is_installed = component_service.check_common_bs_component_installed(api_client, comp_name)
            except Exception as e:
                logger.warning(f"Error checking installation status for {comp_name}: {str(e)}")
        
        # Sidebar should only show installed apps.
        if not is_installed:
            continue
        
        # Get status from database or component service
        try:
            status = component_service.get_component_status(db, comp_name, COMPONENT_TYPE) or "available"
        except Exception as e:
            status = "available"
        
        # Get HTTPRoute hostname if exists
        httproute_hostname = None
        if db_comp and db_comp.httproute_hostname:
            httproute_hostname = db_comp.httproute_hostname
        
        # Get has_ui from component variables
        has_ui = False
        try:
            component_vars = GET_VARIABLES_FUNC(comp_name)
            has_ui = component_vars.get("has_ui", False)
        except Exception as e:
            logger.warning(f"Error getting has_ui for {comp_name}: {str(e)}")
            has_ui = False
        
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


def _build_component_ui_url(component, request: Request, db: Session):
    """Build {url, hostname, protocol} for a component that has httproute_hostname set."""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    from app.services.cluster_service import get_current_cluster_info

    request_protocol = request.headers.get("X-Forwarded-Proto", "").lower()
    request_url_scheme = str(request.url.scheme).lower() if hasattr(request.url, "scheme") else ""
    origin_header = request.headers.get("Origin", "")
    origin_is_https = origin_header.startswith("https://")
    client_is_https = origin_is_https or request_protocol == "https" or request_url_scheme == "https"
    protocol = "https" if client_is_https else "http"

    cluster_info = get_current_cluster_info(db)
    if cluster_info:
        try:
            configuration = client.Configuration()
            configuration.host = cluster_info["api_url"].rstrip("/")
            configuration.api_key_prefix["authorization"] = "Bearer"
            configuration.api_key["authorization"] = cluster_info["token"]
            configuration.verify_ssl = K8S_VERIFY_SSL
            api_client = client.ApiClient(configuration)
            custom_api = client.CustomObjectsApi(api_client)
            try:
                gateway = custom_api.get_namespaced_custom_object(
                    group="gateway.networking.k8s.io", version="v1",
                    namespace=get_default_namespace(db), plural="gateways", name="weaverai-gateway-fabric"
                )
                listeners = gateway.get("spec", {}).get("listeners", [])
                for listener in listeners:
                    if listener.get("protocol", "").upper() == "HTTP":
                        pass
                    elif listener.get("protocol", "").upper() == "HTTPS" or listener.get("tls"):
                        pass
                protocol = "https" if client_is_https else "http"
            except ApiException:
                pass
            except Exception:
                pass
        except Exception:
            pass

    url = f"{protocol}://{component.httproute_hostname}"
    return {"url": url, "hostname": component.httproute_hostname, "protocol": protocol}


@router.get("/{name}/proxy")
@router.get("/{name}/proxy/")
def _redirect_legacy_proxy_to_httproute(name: str, request: Request, db: Session = Depends(get_db)):
    """Backward compat: old frontend iframe requested .../proxy/; redirect to HTTPRoute URL so it loads."""
    from fastapi.responses import RedirectResponse
    try:
        out = ensure_common_bs_component_httproute(name, request, db)
        return RedirectResponse(url=out["url"], status_code=302)
    except HTTPException:
        raise


@router.get("/{name}/url")
def get_common_bs_component_url(name: str, request: Request, db: Session = Depends(get_db)):
    """Get URL for a common-bs component's UI (from HTTPRoute)"""
    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)
    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    if not component.httproute_hostname:
        raise HTTPException(status_code=404, detail=f"Component '{name}' does not have an HTTPRoute")
    return _build_component_ui_url(component, request, db)


@router.post("/{name}/ensure-httproute")
def ensure_common_bs_component_httproute(name: str, request: Request, db: Session = Depends(get_db)):
    """Read HTTPRoute hostname from cluster (pipeline-applied routes only). Returns { url, hostname } for UI iframe."""
    return ensure_httproute_read_only_helper(
        name=name,
        component_type=COMPONENT_TYPE,
        request=request,
        db=db,
        get_variables_func=GET_VARIABLES_FUNC,
        build_ui_url=lambda c, req: _build_component_ui_url(c, req, db),
    )


@router.get("/{name}/services", response_model=schemas.ComponentServicesResponse)
def get_common_bs_component_services(name: str, db: Session = Depends(get_db)):
    """Get list of Services created by the Helm release for a component"""
    from app.services.httproute_service import list_helm_release_services
    from app.services.cluster_service import get_current_cluster_info
    
    # Get component from database to get namespace and release info
    component = component_service.get_component_or_reconcile(db, name, COMPONENT_TYPE)

    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")

    if not component.namespace:
        raise HTTPException(status_code=400, detail=f"Component '{name}' is not installed or namespace is unknown")
    
    # Get cluster info
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # Get release name from component variables (RELEASE_NAME from pipeline vars)
    try:
        component_vars = GET_VARIABLES_FUNC(name)
        pipeline_vars = component_vars.get("pipeline_vars", {})
        release_name = None
        
        # Try to get RELEASE_NAME from pipeline vars
        if "RELEASE_NAME" in pipeline_vars:
            release_def = pipeline_vars["RELEASE_NAME"]
            if isinstance(release_def, dict) and "default" in release_def:
                release_name = release_def["default"]
            elif isinstance(release_def, str):
                release_name = release_def
        else:
            # Fallback to component name
            release_name = name.lower()
    except Exception as e:
        logger.warning(f"Could not get release name from variables, using component name: {str(e)}")
        release_name = name.lower()
    
    # List services for the Helm release
    services = list_helm_release_services(
        namespace=component.namespace,
        release_name=release_name or "",
        cluster_api_url=cluster_info["api_url"],
        cluster_token=cluster_info["token"]
    )
    
    # Convert to ServiceInfo objects
    service_infos = []
    for svc in services:
        ports = [schemas.ServicePortInfo(**port) for port in svc.get("ports", [])]
        service_infos.append(schemas.ServiceInfo(
            name=svc["name"],
            ports=ports,
            labels=svc.get("labels")
        ))
    
    return schemas.ComponentServicesResponse(services=service_infos)


@router.post("/{name}/httproute", response_model=schemas.CreateHttpRouteResponse)
def create_common_bs_component_httproute(
    name: str,
    request: schemas.CreateHttpRouteRequest,
    db: Session = Depends(get_db),
):
    raise HTTPException(
        status_code=410,
        detail="Programmatic HTTPRoute creation is removed. Use install pipeline YAML and choose the main UI route when installing.",
    )


@router.post("/auto-create-httproutes")
def auto_create_httproutes_for_installed_components(db: Session = Depends(get_db)):
    raise HTTPException(
        status_code=410,
        detail="Auto-create HTTPRoutes is removed. Routes must be applied by component pipelines only.",
    )


def queue_auto_install_all_common_bs_components(db: Session):
    """Queue auto-install for all uninstalled common-bs components with default values."""
    from app.services.cluster_service import get_current_cluster_info
    from app.services import component_service, installation_service
    from kubernetes import client
    
    # Get cluster info
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # Discover all common-bs components
    all_components = DISCOVER_FUNC()
    
    # Configure Kubernetes client for installation status check
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    api_client = client.ApiClient(configuration)
    
    queued_components = []
    errors = []
    to_install = []  # (comp_name, variables); ordered + gated below so garage goes first

    for comp_info in all_components:
        comp_name = comp_info["name"]
        
        try:
            # Check if component is already installed
            is_installed = component_service.check_common_bs_component_installed(api_client, comp_name)
            
            # Also check database status
            db_comp = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == comp_name
            ).first()
            
            if db_comp and db_comp.installation_state == "installing":
                logger.info(f"Skipping {comp_name}: installation already in progress")
                continue
            
            if is_installed:
                logger.info(f"Skipping {comp_name}: already installed")
                continue
            
            # Get component variables to extract defaults
            try:
                component_vars = GET_VARIABLES_FUNC(comp_name)
                pipeline_vars = component_vars.get("pipeline_vars", {})
                has_ui = component_vars.get("has_ui", False)
            except Exception as e:
                logger.warning(f"Error getting variables for {comp_name}: {str(e)}")
                errors.append(f"{comp_name}: Failed to get variables - {str(e)}")
                continue

            # Components flagged auto_install: false are excluded from the default
            # bootstrap (still installable manually via the UI/API).
            if not component_vars.get("auto_install", True):
                logger.info(f"Skipping {comp_name}: auto_install disabled")
                continue
            
            # Extract default values from pipeline vars
            variables = {}
            for var_name, var_def in pipeline_vars.items():
                if isinstance(var_def, dict) and "default" in var_def:
                    variables[var_name] = var_def["default"]
                elif isinstance(var_def, str):
                    variables[var_name] = var_def
            
            # Generate hostname for components with UI
            if has_ui:
                namespace = variables.get("NAMESPACE") or get_default_namespace(db)
                # Get Gateway info to generate correct hostname
                from app.services.httproute_service import get_installed_gateway, generate_hostname
                gateway_info = get_installed_gateway(
                    cluster_info["api_url"],
                    cluster_info["token"],
                    get_default_namespace(db),
                )
                
                if gateway_info and gateway_info.get("hostname_pattern"):
                    hostname = generate_hostname(
                        comp_name,
                        namespace,
                        gateway_hostname_pattern=gateway_info.get("hostname_pattern")
                    )
                else:
                    # Fallback to default format (without namespace for wildcard compatibility)
                    hostname = f"{comp_name.lower()}.example.com"
                
                variables["HTTPROUTE_HOSTNAME"] = hostname
                if gateway_info and gateway_info.get("hostname_pattern"):
                    pattern = gateway_info["hostname_pattern"]
                    variables["BASE_DOMAIN"] = pattern[2:] if pattern.startswith("*.") else pattern

            # Defer the actual start so we can order garage first (below).
            to_install.append((comp_name, variables))

        except Exception as e:
            logger.error(f"Error auto-installing {comp_name}: {str(e)}", exc_info=True)
            errors.append(f"{comp_name}: {str(e)}")
            continue

    # Garage (object storage) backs db-dumps, Velero and DCS, so it must be up
    # and its `garage-credentials` Secret present before those install. Start
    # garage first; gate the dependents on the Secret in a background thread so
    # this call (and app startup) returns immediately.
    GARAGE = "garage"
    api_url = cluster_info["api_url"]
    token = cluster_info["token"]

    def _start(name, variables):
        return installation_service.start_installation(
            db=db, component_name=name,
            cluster_api_url=api_url, cluster_token=token,
            variables=variables, component_type=COMPONENT_TYPE,
        )

    garage_item = next((x for x in to_install if x[0] == GARAGE), None)
    rest = [x for x in to_install if x[0] != GARAGE]

    if garage_item:
        if _start(*garage_item):
            queued_components.append(GARAGE)
            logger.info("Queued auto-installation for garage (gating dependents)")
        else:
            errors.append("garage: Installation already in progress or failed to start")

        def _gate_then_queue_rest():
            import time
            from app.database import SessionLocal
            from app.services import backup_service

            # Wait (bounded ~10 min) for garage to publish its credentials.
            # The window spans garage's full install (image pulls, PVC bind,
            # layout init), since this starts when garage is merely queued.
            for _ in range(120):
                try:
                    if backup_service.read_garage_credentials(api_url, token) is not None:
                        break
                except Exception:
                    pass
                time.sleep(5)

            thread_db = SessionLocal()
            try:
                for name, variables in rest:
                    try:
                        installation_service.start_installation(
                            db=thread_db, component_name=name,
                            cluster_api_url=api_url, cluster_token=token,
                            variables=variables, component_type=COMPONENT_TYPE,
                        )
                    except Exception as exc:
                        logger.error("Gated auto-install of %s failed: %s", name, exc, exc_info=True)
            finally:
                thread_db.close()

        threading.Thread(target=_gate_then_queue_rest, daemon=True).start()
        queued_components.extend([n for n, _ in rest])
    else:
        # No garage to install (already present/installed) — queue everything now.
        for name, variables in rest:
            if _start(name, variables):
                queued_components.append(name)
            else:
                errors.append(f"{name}: Installation already in progress or failed to start")

    return {
        "success": True,
        "queued_components": queued_components,
        "errors": errors,
        "message": f"Queued {len(queued_components)} components for installation"
    }


@router.post("/auto-install-all")
def auto_install_all_common_bs_components(db: Session = Depends(get_db)):
    """Auto-install all uninstalled common-bs components with default values"""
    return queue_auto_install_all_common_bs_components(db)


@router.put("/{name}/credentials-url", response_model=schemas.CredentialsUrlResponse)
def set_common_bs_component_credentials_url(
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
