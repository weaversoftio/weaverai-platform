"""Shared helper functions for component API endpoints."""
import logging
from app.k8s_tls import K8S_VERIFY_SSL
from fastapi import HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session
from typing import List, Optional, Callable, Dict, Any, Tuple
from pathlib import Path
from urllib.parse import unquote
from app import schemas, models
from app.services import app_favicon_service, app_history_service, component_service, httproute_reapply, installation_service
from app.services.app_health import build_memo_clients
from app.services.credentials_link import credentials_fields, validate_credentials_url
from app.services.cluster_service import get_current_cluster_info, get_component_deployment_info
from app.services.config_validation import validate_install_variables
from app.services.platform_settings_service import get_default_namespace
from app.services.pipeline_parser import (
    UI_HTTPROUTE_NAME_VARIABLE,
    discover_catalog_httproutes,
    get_pipeline_variables,
    install_pipeline_applies_httproute_yaml,
    parse_pipeline_yaml,
    resolve_main_ui_httproute_name,
)

logger = logging.getLogger(__name__)


def get_components_helper(
    db: Session,
    component_type: str,
    discover_func,
    get_info_func,
    get_variables_func
):
    """Get all available components of a given type."""
    try:
        components = discover_func()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error discovering components: {str(e)}")
    
    # Enrich with installation status
    result = []
    for comp in components:
        try:
            status = component_service.get_component_status(db, comp["name"], component_type)
        except Exception as e:
            # If status check fails, default to available
            status = "available"
        
        # Get database record if exists
        try:
            component_db = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == comp["name"]
            ).first()
        except Exception as e:
            component_db = None
        
        # Get has_ui from component variables
        has_ui = False
        try:
            component_vars = get_variables_func(comp["name"])
            has_ui = component_vars.get("has_ui", False)
        except Exception as e:
            # If we can't get variables, default to False
            has_ui = False
        
        result.append(schemas.ComponentResponse(
            name=comp["name"],
            category=comp.get("category"),
            app_name=comp.get("app_name"),
            version=comp.get("version") or "0.0.0",
            description=comp.get("description"),
            logo=comp.get("logo"),
            **credentials_fields(
                comp.get("credentials_url"),
                component_db.credentials_url if component_db else None,
            ),
            status=status or "available",
            installed_at=component_db.installed_at if component_db else None,
            created_at=component_db.created_at if component_db else None,
            installation_state=component_db.installation_state if component_db else None,
            installation_progress=component_db.installation_progress if component_db else None,
            httproute_hostname=component_db.httproute_hostname if component_db else None,
            ui_httproute_name=component_db.ui_httproute_name if component_db else None,
            main_ui_route=component_db.ui_httproute_name if component_db else None,
            has_ui=has_ui,
            namespace=component_db.namespace if component_db else None
        ))
    
    return result


def get_installed_components_helper(
    db: Session,
    component_type: str,
    discover_func
):
    """Get all installed components of a given type."""
    # Get all component names of this type
    all_components = discover_func()
    component_names = {comp["name"] for comp in all_components}
    
    # Get installed components and filter by type
    installed = component_service.get_installed_components(db)
    
    result = []
    for comp in installed:
        if comp.name in component_names:
            # Get status from Kubernetes check (not database)
            status = component_service.get_component_status(db, comp.name, component_type) or "installed"
            result.append(schemas.ComponentResponse(
                name=comp.name,
                version=comp.version,
                description=comp.description,
                status=status,
                installed_at=comp.installed_at,
                created_at=comp.created_at
            ))
    
    return result


def get_component_status_helper(
    name: str,
    db: Session,
    component_type: str,
    get_info_func
):
    """Get status of a specific component."""
    status = component_service.get_component_status(db, name, component_type)
    
    if status is None:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    
    component_info = get_info_func(name)
    if not component_info:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    
    # Get database record if exists
    component_db = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == name
    ).first()

    has_ui = False
    try:
        cv = component_service.get_component_variables_by_type(name, component_type)
        has_ui = bool(cv.get("has_ui"))
    except Exception:
        has_ui = False

    return schemas.ComponentResponse(
        name=name,
        category=component_info.get("category"),
        app_name=component_info.get("app_name"),
        version=component_info.get("version") or "0.0.0",
        description=component_info.get("description"),
        logo=component_info.get("logo"),
        **credentials_fields(
            component_info.get("credentials_url"),
            component_db.credentials_url if component_db else None,
        ),
        status=status,
        installed_at=component_db.installed_at if component_db else None,
        created_at=component_db.created_at if component_db else None,
        installation_state=component_db.installation_state if component_db else None,
        installation_progress=component_db.installation_progress if component_db else None,
        httproute_hostname=component_db.httproute_hostname if component_db else None,
        ui_httproute_name=component_db.ui_httproute_name if component_db else None,
        main_ui_route=component_db.ui_httproute_name if component_db else None,
        has_ui=has_ui,
        namespace=component_db.namespace if component_db else None,
    )


def ensure_httproute_read_only_helper(
    name: str,
    component_type: str,
    request: Request,
    db: Session,
    get_variables_func,
    build_ui_url: Callable[[Any, Request], Dict[str, str]],
):
    """
    Sync httproute_hostname from cluster using stored main UI route or single-route catalog fallback.
    """
    from app.services.httproute_service import read_ui_hostname_read_only

    component = component_service.get_component_or_reconcile(db, name, component_type)
    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    if not component.namespace:
        raise HTTPException(status_code=400, detail=f"Component '{name}' is not installed or namespace is unknown")

    try:
        has_ui = get_variables_func(name).get("has_ui", False)
    except Exception as exc:
        logger.warning("Error checking has_ui for %s: %s", name, exc)
        raise HTTPException(status_code=400, detail="Could not determine if component has UI") from exc
    if not has_ui:
        raise HTTPException(status_code=400, detail=f"Component '{name}' does not have a UI")

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    component_dir = component_service.resolve_component_dir(name, component_type)
    if (
        component_dir
        and component_dir.exists()
        and not (component.ui_httproute_name or "").strip()
    ):
        routes = discover_catalog_httproutes(component_dir)
        if len(routes) == 1:
            rn = routes[0].get("name")
            if isinstance(rn, str) and rn.strip():
                component.ui_httproute_name = rn.strip()
                db.commit()

    def _read_hostname():
        return read_ui_hostname_read_only(
            name,
            component.namespace,
            cluster_info["api_url"],
            cluster_info["token"],
            component.ui_httproute_name,
            component_dir,
        )

    # Fast path: if the route already resolves, answer now. Re-applying
    # httproute.yaml (so response-header filters like CSP / X-Frame-Options track
    # the catalog) is a `kubectl apply` -- seconds -- so it runs in the background,
    # at most once per component per cooldown window.
    hostname, err_kind, err_detail = _read_hostname()
    apply_ok, apply_logs = True, ""
    if err_kind is None:
        api_url, token, namespace = cluster_info["api_url"], cluster_info["token"], component.namespace

        def _reapply_in_background() -> None:
            from app.database import SessionLocal

            bg_db = SessionLocal()
            try:
                ok, logs, _did = apply_catalog_httproute_yaml_if_configured(
                    name, component_type, namespace, api_url, token, db=bg_db
                )
                if not ok:
                    logger.warning("Background re-apply of httproute.yaml for %s failed: %s", name, logs)
            finally:
                bg_db.close()

        httproute_reapply.schedule((component_type, name), _reapply_in_background)
    else:
        # Route unreadable: apply now (this is what creates it), then read again. A transient
        # apply failure must NOT block a route that resolves, so it is only surfaced below.
        apply_ok, apply_logs, _did_apply = apply_catalog_httproute_yaml_if_configured(
            name,
            component_type,
            component.namespace,
            cluster_info["api_url"],
            cluster_info["token"],
            db=db,
        )
        if not apply_ok:
            logger.warning("Re-apply of httproute.yaml for %s failed: %s", name, apply_logs)
        hostname, err_kind, err_detail = _read_hostname()

    if err_kind:
        # Route unreadable AND the re-apply that would have created it failed: surface that cause.
        if err_kind == "not_found" and not apply_ok:
            raise HTTPException(
                status_code=500,
                detail=apply_logs or "Failed to apply httproute.yaml from component catalog",
            )
        status_code = 502 if err_kind == "api_error" else 404
        raise HTTPException(status_code=status_code, detail=err_detail)

    if component.httproute_hostname != hostname:
        component.httproute_hostname = hostname
        db.commit()

    return build_ui_url(component, request)


def set_credentials_url_helper(
    name: str,
    body: schemas.CredentialsUrlUpdate,
    db: Session,
    component_type: str,
    get_info_func,
) -> schemas.CredentialsUrlResponse:
    """Set or clear the admin override of the app's Credentials (Vaultwarden) link.

    Admin-only by the authz middleware (non-GET). Stored in the platform DB, so a
    catalog sync can't overwrite it; clearing falls back to the catalog default.
    """
    info = get_info_func(name)
    if not info:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    try:
        url = validate_credentials_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    row = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == name
    ).first()
    if row is None:
        row = models.InfrastructureComponent(
            name=name,
            version=info.get("version") or "0.0.0",
            description=info.get("description"),
            status="uninstalled",
        )
        db.add(row)
    row.credentials_url = url
    db.commit()
    return schemas.CredentialsUrlResponse(
        **credentials_fields(info.get("credentials_url"), row.credentials_url)
    )


def get_catalog_httproutes_helper(name: str, component_type: str):
    """List HTTPRoute manifests discovered under the component catalog directory."""
    component_dir = component_service.resolve_component_dir(name, component_type)
    if not component_dir or not component_dir.exists():
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    from app.services.pipeline_parser import discover_catalog_httproutes

    raw = discover_catalog_httproutes(component_dir)
    return schemas.CatalogHttpRoutesResponse(
        routes=[schemas.CatalogHttpRouteEntry(**r) for r in raw]
    )


def _platform_domain_from_gateway(gateway_info: Optional[Dict[str, Any]]) -> Optional[str]:
    """Extract the platform base domain (e.g. 192.0.2.200.nip.io) from gateway info."""
    if not gateway_info:
        return None
    pattern = gateway_info.get("hostname_pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        return None
    domain = pattern.strip()
    if domain.startswith("*."):
        domain = domain[2:]
    return domain or None


def _apply_gateway_hostname_defaults(
    pipeline_vars: Dict[str, Any],
    component_name: str,
    namespace: str,
    gateway_info: Optional[Dict[str, Any]],
) -> None:
    """Rewrite hostname-var defaults to the live platform domain, preserving the service label.

    Mutates pipeline_vars in place. For HTTPROUTE_HOSTNAME / *_HOSTNAME vars, keeps the first DNS
    label of the existing default (falling back to the component name) and swaps the domain to the
    gateway's platform domain so the install form prefills <service>.<platform-domain>.
    """
    platform_domain = _platform_domain_from_gateway(gateway_info)
    if not platform_domain:
        return
    for var_name, var_def in pipeline_vars.items():
        is_primary = var_name == "HTTPROUTE_HOSTNAME"
        if not (is_primary or var_name.endswith("_HOSTNAME")):
            continue
        existing_default = None
        if isinstance(var_def, dict):
            existing_default = var_def.get("default")
        elif isinstance(var_def, str):
            existing_default = var_def
        label = None
        if isinstance(existing_default, str) and existing_default.strip():
            label = existing_default.strip().split(".", 1)[0]
        if not label:
            # Only the primary app host is auto-named from the component. Secondary
            # *_HOSTNAME vars that ship an empty default (e.g. KEYCLOAK_AUTH_HOSTNAME)
            # are optional inputs — leave them blank so they don't prefill and trip
            # the all-or-nothing OIDC gate for no-SSO installs.
            if not is_primary:
                continue
            label = component_name.lower()
        new_default = f"{label}.{platform_domain}"
        if isinstance(var_def, dict):
            var_def["default"] = new_default
        else:
            pipeline_vars[var_name] = new_default


def _apply_persisted_variable_overrides(
    pipeline_vars: Dict[str, Any],
    persisted: Dict[str, Any],
) -> None:
    """Overlay a component's persisted install variables onto pipeline_vars defaults.

    Mutates pipeline_vars in place. Makes the install/edit-config form show the value
    actually deployed, not just the catalog default, so re-submitting an unedited form
    doesn't revert a prior customization.
    """
    for var_name, value in persisted.items():
        var_def = pipeline_vars.get(var_name)
        if isinstance(var_def, dict):
            var_def["default"] = value
        elif var_name in pipeline_vars:
            pipeline_vars[var_name] = value


def get_component_variables_helper(
    name: str,
    component_type: str,
    get_variables_func,
    db: Optional[Session] = None,
):
    """Get required variables for a component installation."""
    try:
        variables = get_variables_func(name)
        pipeline_vars = variables.get("pipeline_vars", {}) or {}
        if db is not None:
            try:
                cluster_info = get_current_cluster_info(db)
                if cluster_info:
                    from app.services.httproute_service import get_installed_gateway

                    default_namespace = get_default_namespace(db)
                    gateway_info = get_installed_gateway(
                        cluster_info["api_url"], cluster_info["token"], default_namespace
                    )
                    namespace = default_namespace
                    ns_def = pipeline_vars.get("NAMESPACE")
                    if isinstance(ns_def, dict) and isinstance(ns_def.get("default"), str):
                        namespace = ns_def["default"]
                    elif isinstance(ns_def, str):
                        namespace = ns_def
                    _apply_gateway_hostname_defaults(
                        pipeline_vars, name, namespace, gateway_info
                    )
            except Exception:
                logger.warning(
                    "Failed to apply gateway hostname defaults for %s", name, exc_info=True
                )
            try:
                persisted_variables = component_service.load_persisted_install_variables(db, name)
                if persisted_variables:
                    _apply_persisted_variable_overrides(pipeline_vars, persisted_variables)
            except Exception:
                logger.warning(
                    "Failed to apply persisted variable overrides for %s", name, exc_info=True
                )
        return schemas.ComponentVariablesResponse(
            pipeline_vars=pipeline_vars,
            values_yaml=variables.get("values_yaml"),
            has_ui=variables.get("has_ui", False)
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting variables: {str(e)}")


def _extract_var_name_from_hostname_template(hostname_template: str) -> Optional[str]:
    template = (hostname_template or "").strip()
    if template.startswith("${") and template.endswith("}"):
        candidate = template[2:-1].strip()
        return candidate or None
    if template.startswith("$"):
        candidate = template[1:].strip()
        return candidate or None
    return None


def _resolve_selected_route_hostname(
    selected_route: Dict[str, Any],
    variables_payload: Dict[str, Any],
    pipeline_vars: Dict[str, Any],
) -> Optional[str]:
    hostnames = selected_route.get("hostnames") or []
    if not isinstance(hostnames, list):
        return None
    first_hostname = next((h.strip() for h in hostnames if isinstance(h, str) and h.strip()), None)
    if not first_hostname:
        return None

    var_name = _extract_var_name_from_hostname_template(first_hostname)
    if not var_name:
        return first_hostname

    raw_value = variables_payload.get(var_name)
    if isinstance(raw_value, str) and raw_value.strip():
        return raw_value.strip()

    var_def = pipeline_vars.get(var_name)
    if isinstance(var_def, dict):
        default_value = var_def.get("default")
        if isinstance(default_value, str) and default_value.strip():
            return default_value.strip()
    elif isinstance(var_def, str) and var_def.strip():
        return var_def.strip()

    return None


def _install_request_main_ui_pick(install_request: schemas.ComponentInstallRequest) -> str:
    """User-facing main UI route name; accepts main_ui_route or legacy ui_httproute_name."""
    return (install_request.main_ui_route or install_request.ui_httproute_name or "").strip()


def _httproute_hostname_needs_gateway_default(default: str) -> bool:
    """True when install should auto-generate HTTPROUTE_HOSTNAME from the Gateway pattern."""
    d = (default or "").strip()
    if not d:
        return True
    if d.endswith(".example.com"):
        return True
    return False


def _build_pipeline_default_variables(
    name: str,
    component_type: str,
    cluster_api_url: str,
    cluster_token: str,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """Default install variables from pipeline.yaml (same idea as auto-install-all)."""
    vars_response = component_service.get_component_variables_by_type(name, component_type)
    pipeline_vars = vars_response.get("pipeline_vars", {})
    has_ui = bool(vars_response.get("has_ui"))
    variables: Dict[str, Any] = {}
    for var_name, var_def in pipeline_vars.items():
        if isinstance(var_def, dict) and "default" in var_def:
            variables[var_name] = var_def["default"]
        elif isinstance(var_def, str):
            variables[var_name] = var_def
    if has_ui:
        current_hostname = (variables.get("HTTPROUTE_HOSTNAME") or "").strip()
        if _httproute_hostname_needs_gateway_default(current_hostname):
            fallback_namespace = get_default_namespace(db) if db is not None else "platform"
            namespace = variables.get("NAMESPACE") or fallback_namespace
            from app.services.httproute_service import get_installed_gateway, generate_hostname

            gateway_info = get_installed_gateway(cluster_api_url, cluster_token, fallback_namespace)
            if gateway_info and gateway_info.get("hostname_pattern"):
                hostname = generate_hostname(
                    name,
                    namespace,
                    gateway_hostname_pattern=gateway_info.get("hostname_pattern"),
                )
            else:
                hostname = f"{name.lower()}.example.com"
            variables["HTTPROUTE_HOSTNAME"] = hostname
    return variables


def _rollout_variables_for_httproute(
    name: str,
    component_type: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    db: Optional[Session] = None,
) -> Dict[str, str]:
    """Pipeline variable dict for apply_yaml httproute.yaml (all string values for kubectl substitution)."""
    raw = _build_pipeline_default_variables(name, component_type, cluster_api_url, cluster_token, db=db)
    raw["NAMESPACE"] = namespace
    if not (raw.get("BASE_DOMAIN") or "").strip():
        derived = _derive_base_domain_from_hostname(raw.get("HTTPROUTE_HOSTNAME"))
        if derived:
            raw["BASE_DOMAIN"] = derived
    out: Dict[str, str] = {}
    for k, v in raw.items():
        if v is None:
            out[k] = ""
        elif isinstance(v, bool):
            out[k] = "true" if v else "false"
        else:
            out[k] = str(v)
    return out


def apply_catalog_httproute_yaml_if_configured(
    name: str,
    component_type: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    db: Optional[Session] = None,
) -> Tuple[bool, str, bool]:
    """
    If pipeline.yaml applies httproute.yaml, run that rollout (same as install pipeline apply step).

    Returns:
        (success, message_or_logs, did_run_rollout)
    """
    component_dir = component_service.resolve_component_dir(name, component_type)
    if not component_dir or not component_dir.exists():
        return False, f"Component directory not found for '{name}'", False
    if not install_pipeline_applies_httproute_yaml(component_dir):
        return True, "Pipeline does not apply httproute.yaml; skipped.", False

    vars_str = _rollout_variables_for_httproute(
        name, component_type, namespace, cluster_api_url, cluster_token, db=db
    )
    ok, logs = component_service.execute_yaml_file_rollout(
        component_name=name,
        component_type=component_type,
        filename="httproute.yaml",
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        variables=vars_str,
        apply_only=True,
        db=db,
    )
    return ok, logs or "", True


def _derive_base_domain_from_hostname(hostname: Optional[str]) -> Optional[str]:
    host = (hostname or "").strip().rstrip(".")
    if not host:
        return None
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].split(":", 1)[0]
    labels = [part for part in host.split(".") if part]
    if len(labels) < 2:
        return None
    base_domain = ".".join(labels[1:])
    return base_domain if "." in base_domain else None


def update_main_ui_route_helper(
    name: str,
    body: schemas.MainUiRouteUpdateRequest,
    db: Session,
    component_type: str,
) -> schemas.MainUiRouteUpdateResponse:
    """
    Update which HTTPRoute is used for the main UI (sidebar iframe) after install.
    Validates against catalog HTTPRoutes and refreshes httproute_hostname from the cluster.
    """
    from app.services.httproute_service import read_httproute_hostname_from_cluster

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    component = component_service.get_component_or_reconcile(db, name, component_type)
    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    if not component.namespace:
        raise HTTPException(
            status_code=400,
            detail=f"Component '{name}' is not installed or namespace is unknown",
        )

    try:
        cv = component_service.get_component_variables_by_type(name, component_type)
        if not cv.get("has_ui"):
            raise HTTPException(
                status_code=400,
                detail=f"Component '{name}' does not have a web UI",
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("has_ui check for %s: %s", name, exc)
        raise HTTPException(
            status_code=400,
            detail="Could not determine if component has a UI",
        ) from exc

    component_dir = component_service.resolve_component_dir(name, component_type)
    routes = discover_catalog_httproutes(component_dir) if component_dir and component_dir.exists() else []
    valid = {r["name"] for r in routes if isinstance(r.get("name"), str) and r["name"].strip()}
    pick = (body.main_ui_route or "").strip()
    if not pick:
        raise HTTPException(status_code=400, detail="main_ui_route is required")
    if not valid:
        raise HTTPException(
            status_code=400,
            detail="No HTTPRoute manifests found in the component catalog.",
        )
    if pick not in valid:
        raise HTTPException(
            status_code=400,
            detail=f"main_ui_route must be one of: {', '.join(sorted(valid))}",
        )

    component.ui_httproute_name = pick
    db.commit()

    apply_ok, apply_logs, _did_apply = apply_catalog_httproute_yaml_if_configured(
        name,
        component_type,
        component.namespace,
        cluster_info["api_url"],
        cluster_info["token"],
        db=db,
    )
    if not apply_ok:
        raise HTTPException(
            status_code=500,
            detail=apply_logs or "Failed to apply httproute.yaml from component catalog",
        )

    hn, err_kind, err_detail = read_httproute_hostname_from_cluster(
        name,
        component.namespace,
        cluster_info["api_url"],
        cluster_info["token"],
        httproute_name=pick,
    )

    if err_kind in ("not_found", "no_hostname"):
        for r in routes:
            if r.get("name") != pick:
                continue
            for raw in r.get("hostnames") or []:
                if not isinstance(raw, str):
                    continue
                h = raw.strip()
                if not h or "$" in h or "${" in h:
                    continue
                hn = h
                err_kind = None
                err_detail = None
                break
            break

    if err_kind:
        status_code = 502 if err_kind == "api_error" else 404
        raise HTTPException(status_code=status_code, detail=err_detail or "Could not read HTTPRoute")

    component.httproute_hostname = hn
    db.commit()

    return schemas.MainUiRouteUpdateResponse(
        success=True,
        message=f"Main UI route set to {pick}; HTTPRoute reapplied from catalog",
        main_ui_route=pick,
        httproute_hostname=hn,
    )


def _validate_oidc_inputs(
    variables: Dict[str, Any], pipeline_data: Dict[str, Any]
) -> None:
    """Reject install when OIDC pipeline inputs are partially configured."""
    from app.services.pipeline_execution_service import (
        _OIDC_REQUIRED_INPUTS,
        _oidc_inputs_state,
        _pipeline_declares_oidc,
    )

    if not _pipeline_declares_oidc(pipeline_data):
        return

    merged: Dict[str, Any] = {}
    for var_name, var_def in (pipeline_data.get("vars") or {}).items():
        if isinstance(var_def, dict):
            merged[var_name] = var_def.get("default", "")
        else:
            merged[var_name] = var_def
    merged.update(variables)

    if _oidc_inputs_state(merged) != "partial":
        return

    missing = [field for field in _OIDC_REQUIRED_INPUTS if not (merged.get(field) or "").strip()]
    raise HTTPException(
        status_code=400,
        detail=(
            "OIDC configuration is incomplete. "
            f"Missing: {', '.join(missing)}. "
            "Leave all OIDC fields empty to install without SSO."
        ),
    )


def install_component_helper(
    name: str,
    install_request: schemas.ComponentInstallRequest,
    db: Session,
    component_type: str,
    actor: Optional[Dict[str, str]] = None,
    kind: Optional[str] = None,
):
    """Start installation of a component in background."""
    # Get current cluster info
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # Check if component exists first to give better error message
    try:
        component_info = component_service.get_component_info(name, component_type)
        if not component_info:
            raise HTTPException(
                status_code=404,
                detail=f"Component '{name}' not found"
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Error checking component info for {name}: {str(e)}")
        # Continue anyway, let start_installation handle it

    component_db = (
        db.query(models.InfrastructureComponent)
        .filter(models.InfrastructureComponent.name == name)
        .first()
    )
    stored_ui = (component_db.ui_httproute_name or "").strip() if component_db else ""

    reinstall_upgrade = bool(getattr(install_request, "reinstall_upgrade", False))
    if reinstall_upgrade:
        try:
            from kubernetes import client

            configuration = client.Configuration()
            configuration.host = cluster_info["api_url"].rstrip("/")
            configuration.api_key_prefix["authorization"] = "Bearer"
            configuration.api_key["authorization"] = cluster_info["token"]
            configuration.verify_ssl = False
            api_client = client.ApiClient(configuration)
            if not component_service.check_component_installed_by_type(api_client, name, component_type, db=db):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Component '{name}' is not installed in the cluster. "
                        "Reinstall upgrade only applies to an existing installation; use Install instead."
                    ),
                )
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Could not verify cluster install for %s: %s", name, exc)
            raise HTTPException(
                status_code=400,
                detail=f"Could not verify installation status for '{name}': {exc}",
            ) from exc

    component_dir = component_service.resolve_component_dir(name, component_type)
    catalog_routes: List[Dict[str, Any]] = []
    has_ui = False
    pipeline_data: Dict[str, Any] = {}
    if component_dir and component_dir.exists():
        try:
            pipeline_data = parse_pipeline_yaml(component_dir)
            has_ui = bool(pipeline_data.get("has_ui"))
            catalog_routes = discover_catalog_httproutes(component_dir)
        except Exception:
            catalog_routes = []

    request_pick = _install_request_main_ui_pick(install_request)
    chosen_for_pipeline: Optional[str] = None
    if has_ui:
        chosen_for_pipeline, err = resolve_main_ui_httproute_name(
            has_ui,
            catalog_routes,
            request_pick,
            stored_ui,
            install_context=True,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)

    persisted_variables = (
        component_service.load_persisted_install_variables(db, name) if component_db else {}
    )

    if reinstall_upgrade:
        defaults = _build_pipeline_default_variables(
            name, component_type, cluster_info["api_url"], cluster_info["token"]
        )
        variables_payload = {
            **defaults,
            **persisted_variables,
            **dict(install_request.variables or {}),
        }
        if component_db and component_db.namespace:
            variables_payload["NAMESPACE"] = component_db.namespace
    else:
        variables_payload = {**persisted_variables, **dict(install_request.variables or {})}

    if chosen_for_pipeline:
        variables_payload[UI_HTTPROUTE_NAME_VARIABLE] = chosen_for_pipeline

    # BASE_DOMAIN is no longer a user-entered field; derive it from the primary hostname so
    # pipeline steps that still reference $BASE_DOMAIN (keycloak host, n8n webhooks) keep working.
    base_domain = variables_payload.get("BASE_DOMAIN")
    base_domain_missing = not (isinstance(base_domain, str) and base_domain.strip())
    if base_domain_missing:
        # Prefer the explicit primary hostname (HTTPROUTE_HOSTNAME).
        derived_base_domain = _derive_base_domain_from_hostname(
            variables_payload.get("HTTPROUTE_HOSTNAME")
        )
        # Fall back to the selected catalog HTTPRoute hostname.
        if not derived_base_domain and chosen_for_pipeline and catalog_routes:
            selected_route = next(
                (r for r in catalog_routes if r.get("name") == chosen_for_pipeline), None
            )
            if selected_route:
                pipeline_vars: Dict[str, Any] = {}
                try:
                    vars_response = component_service.get_component_variables_by_type(name, component_type)
                    pipeline_vars = vars_response.get("pipeline_vars", {})
                except Exception:
                    pipeline_vars = {}

                selected_hostname = _resolve_selected_route_hostname(
                    selected_route=selected_route,
                    variables_payload=variables_payload,
                    pipeline_vars=pipeline_vars,
                )
                derived_base_domain = _derive_base_domain_from_hostname(selected_hostname)
        if derived_base_domain:
            variables_payload["BASE_DOMAIN"] = derived_base_domain

    _validate_oidc_inputs(variables_payload, pipeline_data)

    schema_errors = validate_install_variables(get_pipeline_variables(pipeline_data), variables_payload)
    if schema_errors:
        raise HTTPException(status_code=422, detail="; ".join(schema_errors))

    # Start installation in background (upgrade path: same pipeline, helm upgrade --install, no uninstall)
    started = installation_service.start_installation(
        db=db,
        component_name=name,
        cluster_api_url=cluster_info["api_url"],
        cluster_token=cluster_info["token"],
        variables=variables_payload,
        component_type=component_type,
        allow_reinstall=reinstall_upgrade,
        reinstall_strategy="upgrade",
        audit={
            "actor": actor,
            "kind": kind or app_history_service.kind_for_component_type(component_type),
            "action": "upgrade" if reinstall_upgrade else "install",
        },
    )
    
    if not started:
        # Check database state to provide more specific error
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == name
        ).first()
        
        if component and component.installation_state == "installing":
            raise HTTPException(
                status_code=400,
                detail=f"Installation already in progress for '{name}'. Please wait for it to complete or clear the installation state."
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Could not start installation for '{name}'. The component may not exist or installation is already in progress."
            )
    
    return schemas.InstallationStartResponse(
        success=True,
        message=f"Installation started for {name}",
        component_name=name,
        status_endpoint=f"/api/installations/{name}/status"
    )


def claim_component_helper(
    name: str,
    body: schemas.ComponentClaimRequest,
    db: Session,
    component_type: str,
):
    """Mark an existing helm release as installed without running the install pipeline.

    Verifies named helm releases exist in the target namespace, then writes the same
    DB fields a successful install would (installation_state=completed, installed_at, etc.).
    Re-claim is a no-op for components already in completed state.
    """
    from app.services import component_claim_service

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    try:
        component = component_claim_service.claim_existing_release(
            db,
            name,
            component_type=component_type,
            namespace=body.namespace,
            helm_release_names=body.helm_release_names,
            main_ui_route=body.main_ui_route,
            cluster_api_url=cluster_info["api_url"],
            cluster_token=cluster_info["token"],
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))

    return schemas.ComponentResponse.model_validate(component)


def clear_installation_state_helper(
    name: str,
    db: Session
):
    """Clear installation state from database."""
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == name
    ).first()
    
    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    
    # Clear all installation state
    # Don't update status field - it's now checked from Kubernetes
    component.installed_at = None
    component.installation_state = None
    component.installation_progress = 0
    component.installation_logs = None
    component.installation_error = None
    component.installation_started_at = None
    component.installation_completed_at = None
    component.ui_httproute_name = None

    db.commit()

    return {
        "success": True,
        "message": f"Installation state cleared for {name}"
    }


def uninstall_component_helper(
    name: str,
    variables: Optional[dict],
    db: Session,
    component_type: str,
    get_variables_func,
    actor: Optional[Dict[str, str]] = None,
    kind: Optional[str] = None,
):
    """Uninstall a component."""
    # Get current cluster info
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # If variables not provided in body, fall back to catalog defaults, then the persisted
    # variables from the last install/upgrade (so a customized RELEASE_NAME/NAMESPACE etc.
    # is uninstalled correctly instead of reverting to the catalog default).
    if variables is None:
        variables = {}
        try:
            var_defs = get_variables_func(name)
            for var_name, var_def in var_defs.get("pipeline_vars", {}).items():
                if isinstance(var_def, dict) and "default" in var_def:
                    variables[var_name] = var_def["default"]
        except:
            pass  # If we can't get defaults, use empty dict
        try:
            variables.update(component_service.load_persisted_install_variables(db, name))
        except Exception:
            pass
    
    success, logs = component_service.uninstall_component(
        db=db,
        component_name=name,
        cluster_api_url=cluster_info["api_url"],
        cluster_token=cluster_info["token"],
        variables=variables,
        component_type=component_type
    )
    
    if success:
        app_history_service.record_event(
            db,
            app_name=name,
            kind=kind or app_history_service.kind_for_component_type(component_type),
            action="uninstall",
            actor=actor,
        )
        return schemas.ComponentInstallResult(
            success=True,
            message="Component uninstalled successfully",
            logs=logs
        )
    else:
        return schemas.ComponentInstallResult(
            success=False,
            message="Uninstallation failed",
            logs=logs
        )


def get_component_deployment_helper(
    name: str,
    namespace: Optional[str],
    db: Session
):
    """Get deployment information for a component including pod status."""
    try:
        deployment_info = get_component_deployment_info(
            db, name, namespace, clients=build_memo_clients(db)
        )
        return schemas.ComponentDeploymentInfo(
            namespace=deployment_info.get("namespace"),
            pods=[schemas.PodInfo(**pod) for pod in deployment_info.get("pods", [])],
            deployment_status=deployment_info.get("deployment_status"),
            message=deployment_info.get("message")
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting deployment info: {str(e)}")


def get_installation_logs_helper(
    name: str,
    db: Session,
    component_type: str = "components"
):
    """Get installation and uninstall logs for a component."""
    component = component_service.get_component_or_reconcile(db, name, component_type)

    if not component:
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found")
    
    # Combine installation and uninstall logs
    all_logs = []
    
    if component.installation_logs:
        all_logs.append("=== INSTALLATION LOGS ===\n")
        all_logs.append(component.installation_logs)
        if component.installation_error:
            all_logs.append(f"\n\n=== INSTALLATION ERROR ===\n{component.installation_error}")
    
    if component.uninstall_logs:
        all_logs.append("\n\n=== UNINSTALL LOGS ===\n")
        all_logs.append(component.uninstall_logs)
        if component.uninstall_error:
            all_logs.append(f"\n\n=== UNINSTALL ERROR ===\n{component.uninstall_error}")
    
    return {
        "logs": "\n".join(all_logs) if all_logs else "",
        "error": component.installation_error or component.uninstall_error or "",
        "state": component.installation_state,
        "started_at": component.installation_started_at.isoformat() if component.installation_started_at else None,
        "completed_at": component.installation_completed_at.isoformat() if component.installation_completed_at else None,
        "uninstall_started_at": component.uninstall_started_at.isoformat() if component.uninstall_started_at else None,
        "uninstall_completed_at": component.uninstall_completed_at.isoformat() if component.uninstall_completed_at else None,
    }


def restart_component_helper(
    name: str,
    db: Session,
    actor: Optional[Dict[str, str]] = None,
    kind: str = "component",
):
    """Restart a component by performing rolling restart of its deployments/statefulsets."""
    import subprocess
    import os
    import logging
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    
    logger = logging.getLogger(__name__)
    
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # Get component namespace
    try:
        deployment_info = get_component_deployment_info(db, name)
        namespace = deployment_info.get("namespace")
    except Exception as e:
        logger.error(f"Error getting deployment info for {name}: {str(e)}")
        raise HTTPException(status_code=404, detail=f"Component '{name}' not found or not installed")
    
    if not namespace:
        raise HTTPException(status_code=404, detail=f"Namespace not found for component '{name}'")
    
    # Configure Kubernetes client
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    
    api_client = client.ApiClient(configuration)
    apps_v1 = client.AppsV1Api(api_client)
    
    # Find deployments and statefulsets for this component
    restarted_resources = []
    errors = []
    
    try:
        # Get all deployments in the namespace
        deployments = apps_v1.list_namespaced_deployment(namespace=namespace)
        component_lower = name.lower()
        
        for deployment in deployments.items:
            labels = deployment.metadata.labels or {}
            dep_name = deployment.metadata.name.lower()
            
            # Match by labels or name
            if (component_lower in dep_name or
                labels.get("app.kubernetes.io/name", "").lower() == component_lower or
                labels.get("app.kubernetes.io/instance", "").lower() == component_lower or
                labels.get("app", "").lower() == component_lower):
                # Restart deployment using kubectl rollout restart
                try:
                    env = os.environ.copy()
                    env["KUBECONFIG"] = _create_kubeconfig(cluster_info["api_url"], cluster_info["token"])
                    
                    cmd = [
                        "kubectl", "rollout", "restart",
                        f"deployment/{deployment.metadata.name}",
                        "-n", namespace
                    ]
                    
                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env=env
                    )
                    
                    if result.returncode == 0:
                        restarted_resources.append(f"deployment/{deployment.metadata.name}")
                        logger.info(f"Restarted deployment {deployment.metadata.name}")
                    else:
                        errors.append(f"Failed to restart deployment {deployment.metadata.name}: {result.stderr}")
                except Exception as e:
                    errors.append(f"Error restarting deployment {deployment.metadata.name}: {str(e)}")
        
        # Get all statefulsets in the namespace
        statefulsets = apps_v1.list_namespaced_stateful_set(namespace=namespace)
        
        for statefulset in statefulsets.items:
            labels = statefulset.metadata.labels or {}
            sts_name = statefulset.metadata.name.lower()
            
            # Match by labels or name
            if (component_lower in sts_name or
                labels.get("app.kubernetes.io/name", "").lower() == component_lower or
                labels.get("app.kubernetes.io/instance", "").lower() == component_lower or
                labels.get("app", "").lower() == component_lower):
                # Restart statefulset using kubectl rollout restart
                try:
                    env = os.environ.copy()
                    env["KUBECONFIG"] = _create_kubeconfig(cluster_info["api_url"], cluster_info["token"])
                    
                    cmd = [
                        "kubectl", "rollout", "restart",
                        f"statefulset/{statefulset.metadata.name}",
                        "-n", namespace
                    ]
                    
                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env=env
                    )
                    
                    if result.returncode == 0:
                        restarted_resources.append(f"statefulset/{statefulset.metadata.name}")
                        logger.info(f"Restarted statefulset {statefulset.metadata.name}")
                    else:
                        errors.append(f"Failed to restart statefulset {statefulset.metadata.name}: {result.stderr}")
                except Exception as e:
                    errors.append(f"Error restarting statefulset {statefulset.metadata.name}: {str(e)}")
    
    except ApiException as e:
        raise HTTPException(status_code=500, detail=f"Error querying Kubernetes API: {str(e)}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error restarting component: {str(e)}")
    
    if not restarted_resources:
        raise HTTPException(status_code=404, detail=f"No deployments or statefulsets found for component '{name}'")
    
    message = f"Restarted {len(restarted_resources)} resource(s): {', '.join(restarted_resources)}"
    if errors:
        message += f". Errors: {'; '.join(errors)}"
    
    app_history_service.record_event(db, app_name=name, kind=kind, action="restart", actor=actor)

    return {
        "success": len(errors) == 0,
        "message": message,
        "restarted_resources": restarted_resources,
        "errors": errors
    }


def _create_kubeconfig(api_url: str, token: str) -> str:
    """Create a temporary kubeconfig file for kubectl commands."""
    import tempfile
    import os
    
    # Create temporary kubeconfig file
    kubeconfig_content = f"""apiVersion: v1
kind: Config
clusters:
- cluster:
    server: {api_url.rstrip('/')}
    insecure-skip-tls-verify: true
  name: weaverai-cluster
contexts:
- context:
    cluster: weaverai-cluster
    user: weaverai-user
  name: weaverai-context
current-context: weaverai-context
users:
- name: weaverai-user
  user:
    token: {token}
"""
    
    # Write to temporary file
    fd, kubeconfig_path = tempfile.mkstemp(suffix='.yaml', prefix='kubeconfig-')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(kubeconfig_content)
        return kubeconfig_path
    except Exception:
        os.close(fd)
        raise


def _pod_waiting_reason(pod, container_name):
    """Best-effort 'waiting' reason (e.g. CrashLoopBackOff) for a container,
    read off the pod object already fetched via read_namespaced_pod."""
    statuses = list(pod.status.container_statuses or []) if pod.status else []
    if pod.status:
        statuses += list(pod.status.init_container_statuses or [])
    for cs in statuses:
        if cs.name == container_name and cs.state and cs.state.waiting:
            return cs.state.waiting.reason or cs.state.waiting.message
    return None


def _fetch_pod_logs_with_fallback(v1, pod, pod_name, namespace, container_name, tail_lines, logger):
    """Fetch current-container logs; on a 400 (container waiting/restarting,
    e.g. CrashLoopBackOff) fall back to the previous terminated container's
    logs instead of surfacing an opaque 400."""
    from kubernetes.client.rest import ApiException

    try:
        logs = v1.read_namespaced_pod_log(
            name=pod_name, namespace=namespace, container=container_name,
            tail_lines=tail_lines, timestamps=True,
        )
        return {"logs": logs, "pod": pod_name, "namespace": namespace,
                "container": container_name, "previous": False}
    except ApiException as e:
        if e.status != 400:
            raise
        logger.warning(
            f"Current logs unavailable for {pod_name}/{container_name} (400: {e.reason}); "
            "retrying with previous=True"
        )
        try:
            logs = v1.read_namespaced_pod_log(
                name=pod_name, namespace=namespace, container=container_name,
                tail_lines=tail_lines, timestamps=True, previous=True,
            )
            return {"logs": logs, "pod": pod_name, "namespace": namespace,
                    "container": container_name, "previous": True}
        except ApiException as prev_err:
            reason = _pod_waiting_reason(pod, container_name)
            detail = (
                f"No current or previous logs for {pod_name}/{container_name} "
                f"(pod phase: {pod.status.phase}"
                + (f", waiting: {reason}" if reason else "")
                + f"). Kubernetes error: {prev_err.reason}"
            )
            raise HTTPException(status_code=prev_err.status or 400, detail=detail)


def get_pod_logs_helper(
    name: str,
    pod_name: str,
    namespace: Optional[str],
    tail_lines: Optional[int],
    db: Session
):
    """Get logs from a pod."""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    import logging
    
    logger = logging.getLogger(__name__)
    
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        logger.error(f"No cluster connected when trying to get logs for pod {pod_name} in namespace {namespace}")
        raise HTTPException(status_code=400, detail="No cluster connected")
    
    # Configure Kubernetes client
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    
    api_client = client.ApiClient(configuration)
    v1 = client.CoreV1Api(api_client)
    
    # Use provided namespace, or try to find it, or fall back to the
    # admin-configured platform default namespace
    if not namespace or namespace.strip() == "":
        try:
            deployment_info = get_component_deployment_info(db, name)
            namespace = deployment_info.get("namespace")
        except:
            namespace = get_default_namespace(db)
    
    if not namespace or namespace.strip() == "":
        raise HTTPException(status_code=404, detail="Namespace not found for component")
    
    try:
        # First verify the pod exists and get container information
        try:
            pod = v1.read_namespaced_pod(name=pod_name, namespace=namespace)
            logger.info(f"Found pod {pod_name} in namespace {namespace}, phase: {pod.status.phase}")
            
            # Get container names from the pod
            container_names = [container.name for container in pod.spec.containers] if pod.spec.containers else []
            init_container_names = [container.name for container in pod.spec.init_containers] if pod.spec.init_containers else []
            all_containers = init_container_names + container_names
            
            logger.info(f"Pod has containers: {all_containers}")
            
            # Select the main container (prefer non-init containers, and prefer the first one)
            # For Gateway-Fabric, the main container is likely "nginx-gateway"
            container_name = None
            if container_names:
                # Prefer containers with common names that indicate they're the main container
                preferred_names = ["nginx-gateway", "nginx", "gateway", "controller", "main"]
                for preferred in preferred_names:
                    if preferred in container_names:
                        container_name = preferred
                        break
                # If no preferred name found, use the first non-init container
                if not container_name:
                    container_name = container_names[0]
            elif all_containers:
                # Fallback to first container if no regular containers found
                container_name = all_containers[0]
            
            if not container_name:
                raise HTTPException(status_code=400, detail="Pod has no containers")
            
            logger.info(f"Using container: {container_name} for logs")
            
        except HTTPException:
            raise
        except ApiException as pod_err:
            logger.error(f"Pod {pod_name} not found in namespace {namespace}: {pod_err.reason} (status: {pod_err.status})")
            raise HTTPException(status_code=pod_err.status, detail=f"Pod not found: {pod_err.reason}")
        
        # Get logs from the pod with the specified container
        return _fetch_pod_logs_with_fallback(v1, pod, pod_name, namespace, container_name, tail_lines, logger)
    except HTTPException:
        raise
    except ApiException as e:
        logger.error(f"Kubernetes API error getting logs: {e.reason} (status: {e.status}, body: {e.body})")
        raise HTTPException(status_code=e.status, detail=f"Error getting logs from Kubernetes: {e.reason}")
    except Exception as e:
        logger.error(f"Unexpected error getting logs: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")


def get_pod_diagnosis_helper(
    name: str,
    pod_name: str,
    namespace: Optional[str],
    db: Session
):
    """Why a pod is not ready: container states, conditions and recent events, in plain language."""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    from app.services.pod_diagnosis import fetch_pod_diagnosis

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    if not namespace or namespace.strip() == "":
        try:
            namespace = get_component_deployment_info(db, name).get("namespace")
        except Exception:
            namespace = get_default_namespace(db)
    if not namespace or namespace.strip() == "":
        raise HTTPException(status_code=404, detail="Namespace not found for component")

    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    v1 = client.CoreV1Api(client.ApiClient(configuration))

    try:
        return fetch_pod_diagnosis(v1, namespace, pod_name)
    except ApiException as e:
        raise HTTPException(status_code=e.status or 500, detail=f"Could not read the pod: {e.reason}")


def get_pod_describe_helper(
    name: str,
    pod_name: str,
    namespace: Optional[str],
    db: Session
):
    """Get describe output for a pod using kubectl."""
    import subprocess
    import os
    import logging

    logger = logging.getLogger(__name__)

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    if not namespace or namespace.strip() == "":
        try:
            deployment_info = get_component_deployment_info(db, name)
            namespace = deployment_info.get("namespace")
        except Exception:
            namespace = get_default_namespace(db)

    if not namespace or namespace.strip() == "":
        raise HTTPException(status_code=404, detail="Namespace not found for component")

    kubeconfig_path = None
    try:
        kubeconfig_path = _create_kubeconfig(cluster_info["api_url"], cluster_info["token"])
        env = os.environ.copy()
        env["KUBECONFIG"] = kubeconfig_path

        cmd = ["kubectl", "describe", "pod", pod_name, "-n", namespace]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env
        )

        if result.returncode != 0:
            message = (result.stderr or "").strip() or "Failed to describe pod"
            raise HTTPException(status_code=500, detail=message)

        return {
            "describe": result.stdout or "",
            "pod": pod_name,
            "namespace": namespace
        }
    except HTTPException:
        raise
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Timed out while describing pod")
    except Exception as e:
        logger.error(f"Unexpected error describing pod {pod_name}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error describing pod: {str(e)}")
    finally:
        if kubeconfig_path:
            try:
                os.remove(kubeconfig_path)
            except Exception:
                pass


def delete_pod_helper(
    name: str,
    pod_name: str,
    namespace: Optional[str],
    db: Session
):
    """Delete a pod by name in the component namespace."""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    import logging

    logger = logging.getLogger(__name__)

    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")

    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL

    api_client = client.ApiClient(configuration)
    v1 = client.CoreV1Api(api_client)

    if not namespace or namespace.strip() == "":
        try:
            deployment_info = get_component_deployment_info(db, name)
            namespace = deployment_info.get("namespace")
        except Exception:
            namespace = get_default_namespace(db)

    if not namespace or namespace.strip() == "":
        raise HTTPException(status_code=404, detail="Namespace not found for component")

    try:
        v1.delete_namespaced_pod(
            name=pod_name,
            namespace=namespace,
            body=client.V1DeleteOptions(grace_period_seconds=0)
        )
        return {
            "success": True,
            "message": f"Pod '{pod_name}' deletion requested",
            "pod": pod_name,
            "namespace": namespace
        }
    except ApiException as e:
        logger.error(f"Error deleting pod {pod_name} in {namespace}: {e.reason}")
        raise HTTPException(status_code=e.status, detail=f"Error deleting pod: {e.reason}")
    except Exception as e:
        logger.error(f"Unexpected error deleting pod {pod_name}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error deleting pod: {str(e)}")


# The logo is shown as an <img>, but the endpoint can also be opened directly: keep a
# fetched (third-party) image from running anything in the platform's origin.
_FETCHED_LOGO_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
}


def _route_hostname(db: Session, name: str) -> Optional[str]:
    row = (
        db.query(models.InfrastructureComponent.httproute_hostname)
        .filter(models.InfrastructureComponent.name == name)
        .first()
    )
    return row[0] if row else None


def get_component_logo_helper(
    name: str,
    component_type: str,
    get_info_func,
    db: Optional[Session] = None,
):
    """Get logo file for a component.

    With ``db``, a generated letters placeholder is swapped for the app's own favicon when the
    app has a route hostname and publishes one (see app_favicon_service). Without ``db`` the
    file is served exactly as before.
    """
    try:
        # URL decode the component name to handle spaces
        decoded_name = unquote(name)
        component_dir = component_service.resolve_component_dir(decoded_name, component_type)
        if not component_dir:
            raise HTTPException(status_code=404, detail=f"Component '{decoded_name}' not found")
        
        # Get logo path from component info
        component_info = get_info_func(decoded_name)
        if not component_info or not component_info.get("logo"):
            raise HTTPException(status_code=404, detail="Logo not found")
        
        logo_path = component_info["logo"]
        
        # Handle relative paths
        if logo_path.startswith(('http://', 'https://')):
            # External URL - redirect or proxy
            raise HTTPException(status_code=404, detail="External logo URLs not supported")
        
        # Resolve logo file path
        if logo_path.startswith('/'):
            logo_file = Path(logo_path)
        else:
            logo_file = component_dir / logo_path
        
        if not logo_file.exists():
            raise HTTPException(status_code=404, detail=f"Logo file not found: {logo_file}")
        
        # Determine media type
        media_type = "image/svg+xml" if logo_file.suffix == ".svg" else "image/png"
        
        # Read file content and return as response to avoid Content-Length issues
        with open(logo_file, 'rb') as f:
            content = f.read()

        if db is not None and app_favicon_service.is_generated_placeholder(content):
            icon = app_favicon_service.resolve_favicon(component_dir, _route_hostname(db, decoded_name))
            if icon:
                return Response(
                    content=icon.read_bytes(),
                    media_type=app_favicon_service.media_type_for(icon.suffix),
                    headers=_FETCHED_LOGO_HEADERS,
                )

        return Response(content=content, media_type=media_type)
    except HTTPException:
        raise
    except Exception as e:
        import logging
        logging.error(f"Error getting logo for {name}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error getting logo: {str(e)}")
