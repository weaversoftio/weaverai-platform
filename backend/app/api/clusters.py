from app.k8s_tls import K8S_VERIFY_SSL
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import Optional
from app import models, schemas
from app.database import get_db
from app.services.cluster_service import (
    test_cluster_connection,
    get_cluster_overview,
    get_cluster_overview_fast,
    get_cluster_overview_slow,
    get_current_cluster_info,
)
from app.api.component_helpers import get_pod_logs_helper
from app.services.infrastructure_service import (
    get_infrastructure_components_with_status,
    install_infrastructure_component
)
from app.services.platform_settings_service import get_default_namespace
from kubernetes import client

from app.api.auth import get_current_user, get_role_name

router = APIRouter(prefix="/api/clusters", tags=["clusters"])


@router.get("", response_model=list[schemas.ClusterResponse])
def get_clusters(db: Session = Depends(get_db)):
    """Get all clusters"""
    clusters = db.query(models.Cluster).all()
    return clusters


@router.get("/current", response_model=schemas.ClusterResponse)
def get_current_cluster(db: Session = Depends(get_db)):
    """Get currently connected cluster"""
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    return cluster


@router.get("/current/overview", response_model=schemas.ClusterOverviewResponse)
def get_cluster_overview_endpoint(db: Session = Depends(get_db)):
    """Get comprehensive cluster overview with metrics, resources, and components"""
    try:
        overview_data = get_cluster_overview(db)
        
        # Convert to response schema
        return schemas.ClusterOverviewResponse(
            cluster_info=schemas.ClusterInfo(**overview_data['cluster_info']),
            metrics=schemas.Metrics(**overview_data['metrics']),
            resources=schemas.ResourceUsage(**overview_data['resources']),
            node_resources=[
                schemas.NodeResourceRow(**node)
                for node in overview_data.get('node_resources', [])
            ],
            components=[schemas.ComponentResponse(**comp) for comp in overview_data['components']],
            infrastructure_components=[
                schemas.InfrastructureComponentStatus(**comp) 
                for comp in overview_data.get('infrastructure_components', [])
            ],
            operators=[
                schemas.InfrastructureComponentStatus(**comp) 
                for comp in overview_data.get('operators', [])
            ]
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching cluster overview: {str(e)}")


@router.get("/current/overview/fast")
def get_cluster_overview_fast_endpoint(db: Session = Depends(get_db)):
    """Fast section of cluster overview (metrics/resources/components)."""
    try:
        return get_cluster_overview_fast(db)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching fast cluster overview: {str(e)}")


@router.get("/current/overview/slow")
def get_cluster_overview_slow_endpoint(db: Session = Depends(get_db)):
    """Slow section of cluster overview (infrastructure health)."""
    try:
        return get_cluster_overview_slow(db)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching slow cluster overview: {str(e)}")


@router.post("/test", response_model=schemas.ClusterConnectionResult)
def test_connection(test_data: schemas.ClusterConnectionTest):
    """Test cluster connection without saving"""
    success, message = test_cluster_connection(test_data.api_url, test_data.token)
    return schemas.ClusterConnectionResult(
        success=success,
        message=message
    )


@router.post("", response_model=schemas.ClusterResponse)
def create_cluster(cluster: schemas.ClusterCreate, db: Session = Depends(get_db)):
    """Create a new cluster"""
    # Check if cluster with same name exists
    existing = db.query(models.Cluster).filter(models.Cluster.name == cluster.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Cluster with this name already exists")
    
    db_cluster = models.Cluster(
        name=cluster.name,
        api_url=cluster.api_url,
        token=cluster.token,
        is_connected=False
    )
    db.add(db_cluster)
    db.commit()
    db.refresh(db_cluster)
    return db_cluster


@router.get("/{cluster_id}/kubeconfig")
def get_cluster_kubeconfig(
    cluster_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Export kubeconfig YAML. Admin only -- kubeconfig grants direct cluster control."""
    from fastapi.responses import Response

    if get_role_name(db, current_user) != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")

    cluster = db.query(models.Cluster).filter(models.Cluster.id == cluster_id).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")

    name = cluster.name or f"cluster-{cluster_id}"
    yaml = (
        "apiVersion: v1\n"
        "kind: Config\n"
        f"current-context: {name}\n"
        "clusters:\n"
        f"- name: {name}\n"
        "  cluster:\n"
        f"    server: {cluster.api_url}\n"
        "    insecure-skip-tls-verify: true\n"
        "users:\n"
        f"- name: {name}\n"
        "  user:\n"
        f"    token: {cluster.token}\n"
        "contexts:\n"
        f"- name: {name}\n"
        "  context:\n"
        f"    cluster: {name}\n"
        f"    user: {name}\n"
    )
    return Response(content=yaml, media_type="application/yaml")


@router.put("/{cluster_id}/connect", response_model=schemas.ClusterResponse)
def connect_cluster(cluster_id: int, db: Session = Depends(get_db)):
    """Set a cluster as connected (disconnect others)"""
    cluster = db.query(models.Cluster).filter(models.Cluster.id == cluster_id).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    # Disconnect all other clusters
    db.query(models.Cluster).update({"is_connected": False})
    
    # Connect this cluster
    cluster.is_connected = True
    db.commit()
    db.refresh(cluster)
    return cluster


@router.get("/infrastructure/components", response_model=schemas.InfrastructureComponentsListResponse)
def get_infrastructure_components(db: Session = Depends(get_db)):
    """Get list of all infrastructure components with their installation status"""
    try:
        cluster_info = get_current_cluster_info(db)
        if not cluster_info:
            raise HTTPException(status_code=404, detail="No cluster connected")
        
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_info['api_url'].rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_info['token']
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        
        # Get components with status
        components = get_infrastructure_components_with_status(api_client, db=db)
        
        return schemas.InfrastructureComponentsListResponse(
            components=[
                schemas.InfrastructureComponent(
                    name=comp['name'],
                    installed=comp['installed'],
                    directory=comp.get('directory')
                )
                for comp in components
            ]
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching infrastructure components: {str(e)}")


@router.post("/infrastructure/components/install", response_model=schemas.InstallInfrastructureComponentsResponse)
def install_infrastructure_components(
    request: schemas.InstallInfrastructureComponentsRequest,
    db: Session = Depends(get_db),
):
    """Install selected infrastructure components"""
    try:
        cluster_info = get_current_cluster_info(db)
        if not cluster_info:
            raise HTTPException(status_code=404, detail="No cluster connected")
        
        results = []
        for component_name in request.component_names:
            try:
                # Get variables for this component if provided
                component_variables = None
                if request.variables and component_name in request.variables:
                    component_variables = request.variables[component_name]
                
                result = install_infrastructure_component(
                    component_name=component_name,
                    cluster_api_url=cluster_info['api_url'],
                    cluster_token=cluster_info['token'],
                    variables=component_variables,
                    db=db,
                )
                results.append(schemas.InstallInfrastructureComponentResult(
                    component_name=component_name,
                    success=result['success'],
                    message=result['message']
                ))
            except Exception as e:
                results.append(schemas.InstallInfrastructureComponentResult(
                    component_name=component_name,
                    success=False,
                    message=f"Error: {str(e)}"
                ))
        
        # Mark wizard as completed if at least one component was successfully installed
        all_succeeded = all(r.success for r in results)
        if all_succeeded and len(results) > 0:
            cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
            if cluster:
                cluster.wizard_completed = True
                db.commit()
        
        return schemas.InstallInfrastructureComponentsResponse(results=results)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error installing infrastructure components: {str(e)}")


@router.post("/mark-wizard-completed", response_model=schemas.ClusterResponse)
def mark_wizard_completed(db: Session = Depends(get_db)):
    """Mark the setup wizard as completed for the current cluster"""
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    
    cluster.wizard_completed = True
    db.commit()
    db.refresh(cluster)
    return cluster


@router.delete("/{cluster_id}")
def delete_cluster(cluster_id: int, db: Session = Depends(get_db)):
    """Delete a cluster and all related data"""
    cluster = db.query(models.Cluster).filter(models.Cluster.id == cluster_id).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    
    # Delete all infrastructure components associated with this cluster
    # (Since components don't have a direct foreign key, we delete all components)
    # In a more complex system, you might want to keep component history
    db.query(models.InfrastructureComponent).delete()
    
    # Delete the cluster
    db.delete(cluster)
    db.commit()
    
    return {"message": "Cluster deleted successfully", "deleted_id": cluster_id}


@router.get("/infrastructure/{component_name}/pods/{pod_name}/logs")
def get_infrastructure_component_pod_logs(
    component_name: str,
    pod_name: str,
    namespace: Optional[str] = Query(None, description="Namespace of the pod"),
    tail_lines: Optional[int] = Query(500, description="Number of lines to retrieve"),
    db: Session = Depends(get_db),
):
    """Get logs from a pod for an infrastructure component"""
    import logging
    logger = logging.getLogger(__name__)

    namespace = namespace or get_default_namespace(db)
    logger.info(f"Getting logs for infrastructure component: {component_name}, pod: {pod_name}, namespace: {namespace}")

    try:
        return get_pod_logs_helper(
            name=component_name,
            pod_name=pod_name,
            namespace=namespace,
            tail_lines=tail_lines,
            db=db
        )
    except HTTPException as e:
        logger.error(f"Error getting logs: {e.detail} (status: {e.status_code})")
        raise
    except Exception as e:
        logger.error(f"Unexpected error getting logs: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error getting logs: {str(e)}")


@router.put("/headlamp/hostname")
def update_headlamp_hostname(
    request: schemas.UpdateHeadlampHostnameRequest,
    db: Session = Depends(get_db),
):
    """Update Headlamp HTTPRoute hostname"""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    import logging
    import yaml
    import tempfile
    import os
    
    logger = logging.getLogger(__name__)
    
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    
    # Configure Kubernetes client
    configuration = client.Configuration()
    configuration.host = cluster.api_url.rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster.token
    configuration.verify_ssl = K8S_VERIFY_SSL
    
    api_client = client.ApiClient(configuration)
    custom_api = client.CustomObjectsApi(api_client)
    
    default_namespace = get_default_namespace(db)
    try:
        # Get existing HTTPRoute
        httproute = custom_api.get_namespaced_custom_object(
            group="gateway.networking.k8s.io",
            version="v1",
            namespace=default_namespace,
            plural="httproutes",
            name="headlamp-route-fabric"
        )

        # Update hostname
        httproute["spec"]["hostnames"] = [request.hostname]

        # Apply updated HTTPRoute
        custom_api.patch_namespaced_custom_object(
            group="gateway.networking.k8s.io",
            version="v1",
            namespace=default_namespace,
            plural="httproutes",
            name="headlamp-route-fabric",
            body=httproute
        )
        
        logger.info(f"Updated Headlamp HTTPRoute hostname to: {request.hostname}")
        return {"success": True, "message": f"Headlamp hostname updated to {request.hostname}"}
    except ApiException as e:
        logger.error(f"Failed to update Headlamp HTTPRoute: {e.reason} (status: {e.status})")
        raise HTTPException(status_code=e.status, detail=f"Failed to update Headlamp hostname: {e.reason}")
    except Exception as e:
        logger.error(f"Error updating Headlamp HTTPRoute: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error updating Headlamp hostname: {str(e)}")


@router.get("/gateway/info")
def get_gateway_info(db: Session = Depends(get_db)):
    """Get information about the installed Gateway"""
    from app.services.httproute_service import get_installed_gateway
    
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    
    gateway_info = get_installed_gateway(cluster.api_url, cluster.token, get_default_namespace(db))
    
    if gateway_info:
        return {
            "installed": True,
            "name": gateway_info.get("name"),
            "namespace": gateway_info.get("namespace"),
            "hostname_pattern": gateway_info.get("hostname_pattern")
        }
    else:
        return {
            "installed": False,
            "name": None,
            "namespace": None,
            "hostname_pattern": None
        }


@router.get("/headlamp/url")
def get_headlamp_url(db: Session = Depends(get_db)):
    """Get Headlamp dashboard URL"""
    from kubernetes import client
    from kubernetes.client.rest import ApiException
    import logging
    
    logger = logging.getLogger(__name__)
    
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    
    # Configure Kubernetes client
    configuration = client.Configuration()
    configuration.host = cluster.api_url.rstrip('/')
    configuration.api_key_prefix['authorization'] = 'Bearer'
    configuration.api_key['authorization'] = cluster.token
    configuration.verify_ssl = K8S_VERIFY_SSL
    
    api_client = client.ApiClient(configuration)
    custom_api = None
    
    # Try to get HTTPRoute to find the hostname
    hostname = None
    from kubernetes.client import CustomObjectsApi
    custom_api = CustomObjectsApi(api_client)

    default_namespace = get_default_namespace(db)

    # Get HTTPRoute for Headlamp
    logger.info(f"Fetching HTTPRoute: headlamp-route-fabric in namespace {default_namespace}")
    try:
        httproute = custom_api.get_namespaced_custom_object(
            group="gateway.networking.k8s.io",
            version="v1",
            namespace=default_namespace,
            plural="httproutes",
            name="headlamp-route-fabric"
        )
        
        # Extract hostname from HTTPRoute
        hostnames = httproute.get("spec", {}).get("hostnames", [])
        if hostnames:
            hostname = hostnames[0]
            logger.info(f"Found hostname from HTTPRoute 'headlamp-route-fabric': {hostname}")
        else:
            logger.warning("HTTPRoute 'headlamp-route-fabric' found but no hostnames configured")
    except ApiException as e:
        logger.error(f"Failed to get HTTPRoute 'headlamp-route-fabric': {e.reason} (status: {e.status})")
        # Try to list all HTTPRoutes in the namespace to see what's available
        try:
            if custom_api is None:
                from kubernetes.client import CustomObjectsApi
                custom_api = CustomObjectsApi(api_client)
            all_routes = custom_api.list_namespaced_custom_object(
                group="gateway.networking.k8s.io",
                version="v1",
                namespace=default_namespace,
                plural="httproutes"
            )
            route_names = [item.get("metadata", {}).get("name") for item in all_routes.get("items", [])]
            logger.info(f"Available HTTPRoutes in {default_namespace} namespace: {route_names}")
            # Try to find any HTTPRoute that might be for Headlamp
            for route in all_routes.get("items", []):
                route_name = route.get("metadata", {}).get("name", "")
                route_backend = route.get("spec", {}).get("rules", [{}])[0].get("backendRefs", [{}])[0].get("name", "")
                if "headlamp" in route_name.lower() or route_backend == "headlamp":
                    logger.info(f"Found potential Headlamp HTTPRoute: {route_name} (backend: {route_backend})")
                    route_hostnames = route.get("spec", {}).get("hostnames", [])
                    if route_hostnames:
                        hostname = route_hostnames[0]
                        logger.info(f"Using hostname from HTTPRoute '{route_name}': {hostname}")
                        break
        except Exception as list_error:
            logger.error(f"Failed to list HTTPRoutes in {default_namespace} namespace: {str(list_error)}", exc_info=True)
        
        # If still not found, try searching across all namespaces
        if not hostname:
            try:
                if custom_api is None:
                    from kubernetes.client import CustomObjectsApi
                    custom_api = CustomObjectsApi(api_client)
                logger.info("Searching for HTTPRoutes across all namespaces...")
                all_routes_all_ns = custom_api.list_cluster_custom_object(
                    group="gateway.networking.k8s.io",
                    version="v1",
                    plural="httproutes"
                )
                logger.info(f"Found {len(all_routes_all_ns.get('items', []))} HTTPRoutes across all namespaces")
                # Try to find any HTTPRoute that might be for Headlamp
                for route in all_routes_all_ns.get("items", []):
                    route_name = route.get("metadata", {}).get("name", "")
                    route_ns = route.get("metadata", {}).get("namespace", "")
                    # Check backend refs
                    route_backend = None
                    rules = route.get("spec", {}).get("rules", [])
                    if rules:
                        backend_refs = rules[0].get("backendRefs", [])
                        if backend_refs:
                            route_backend = backend_refs[0].get("name", "")
                    
                    if "headlamp" in route_name.lower() or route_backend == "headlamp":
                        logger.info(f"Found potential Headlamp HTTPRoute: {route_name} in namespace {route_ns} (backend: {route_backend})")
                        route_hostnames = route.get("spec", {}).get("hostnames", [])
                        if route_hostnames:
                            hostname = route_hostnames[0]
                            logger.info(f"Using hostname from HTTPRoute '{route_name}' in namespace '{route_ns}': {hostname}")
                            break
            except Exception as cluster_error:
                logger.error(f"Failed to list HTTPRoutes across all namespaces: {str(cluster_error)}", exc_info=True)
    except Exception as e:
        logger.error(f"Error getting HTTPRoute: {str(e)}", exc_info=True)
    
    # Get Gateway to determine protocol (HTTPS vs HTTP)
    protocol = "http"  # Default to HTTP
    try:
        if custom_api is None:
            from kubernetes.client import CustomObjectsApi
            custom_api = CustomObjectsApi(api_client)
        
        # Get Gateway resource
        logger.info(f"Fetching Gateway: weaverai-gateway-fabric in namespace {default_namespace}")
        gateway = custom_api.get_namespaced_custom_object(
            group="gateway.networking.k8s.io",
            version="v1",
            namespace=default_namespace,
            plural="gateways",
            name="weaverai-gateway-fabric"
        )
        
        # Check for HTTPS listener in Gateway
        listeners = gateway.get("spec", {}).get("listeners", [])
        for listener in listeners:
            listener_protocol = listener.get("protocol", "").upper()
            if listener_protocol == "HTTPS":
                protocol = "https"
                logger.info("Found HTTPS listener in Gateway, using HTTPS protocol")
                break
            # Also check if TLS is configured
            if listener.get("tls"):
                protocol = "https"
                logger.info("Found TLS configuration in Gateway listener, using HTTPS protocol")
                break
        
        if protocol == "http":
            logger.info("No HTTPS listener found, using HTTP protocol")
    except ApiException as e:
        logger.warning(f"Failed to get Gateway: {e.reason} (status: {e.status})")
    except Exception as e:
        logger.warning(f"Error getting Gateway: {str(e)}")
    
    # Construct URL using hostname from HTTPRoute
    if hostname:
        url = f"{protocol}://{hostname}"
        logger.info(f"Returning Headlamp URL: {url}")
        return {"url": url, "hostname": hostname, "protocol": protocol}
    
    # Fallback: Try to use known hostname from configuration
    # This is a last resort if HTTPRoute is not found but we know the hostname
    known_hostname = "headlamp.example.com"
    logger.warning(f"No HTTPRoute found, but using known hostname from configuration: {known_hostname}")
    url = f"{protocol}://{known_hostname}"
    logger.info(f"Returning Headlamp URL (from known config): {url}")
    return {"url": url, "hostname": known_hostname, "protocol": protocol}

