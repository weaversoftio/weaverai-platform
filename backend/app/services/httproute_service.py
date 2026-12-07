"""
Service for creating HTTPRoute resources for common-bs components with UI.
"""
from app.k8s_tls import K8S_VERIFY_SSL
import logging
import tempfile
import os
from typing import Dict, Optional, Tuple, Any, List
from pathlib import Path
from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session
import yaml

from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

_GATEWAY_HTTPROUTE_VERSIONS = ("v1", "v1beta1")


def _fetch_httproute_dict(
    custom_api: client.CustomObjectsApi,
    namespace: str,
    name: str,
) -> Optional[Dict[str, Any]]:
    """
    Load an HTTPRoute by name. Tries Gateway API v1 then v1beta1 (clusters differ).
    If GET returns 404 for both, lists HTTPRoutes in the namespace and matches metadata.name.
    """
    group = "gateway.networking.k8s.io"
    plural = "httproutes"
    for version in _GATEWAY_HTTPROUTE_VERSIONS:
        try:
            return custom_api.get_namespaced_custom_object(
                group=group,
                version=version,
                namespace=namespace,
                plural=plural,
                name=name,
            )
        except ApiException as e:
            if e.status == 404:
                continue
            raise
    for version in _GATEWAY_HTTPROUTE_VERSIONS:
        try:
            obj = custom_api.list_namespaced_custom_object(
                group=group,
                version=version,
                namespace=namespace,
                plural=plural,
            )
        except ApiException:
            continue
        for item in obj.get("items") or []:
            meta = item.get("metadata") or {}
            if meta.get("name") == name:
                return item
    return None


def read_httproute_hostname_from_cluster(
    component_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    httproute_name: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Read the first hostname from the named HTTPRoute in namespace.

    Returns:
        (hostname, None, None) on success
        (None, "not_found", user_message) if missing
        (None, "no_hostname", user_message) if spec.hostnames empty
        (None, "api_error", detail) on other errors
    """
    httproute_name = httproute_name or f"{component_name.lower()}-route"
    try:
        configuration = client.Configuration()
        configuration.host = cluster_api_url.rstrip("/")
        configuration.api_key_prefix["authorization"] = "Bearer"
        configuration.api_key["authorization"] = cluster_token
        configuration.verify_ssl = False
        api_client = client.ApiClient(configuration)
        custom_api = client.CustomObjectsApi(api_client)
        route = _fetch_httproute_dict(custom_api, namespace, httproute_name)
        if route is None:
            return (
                None,
                "not_found",
                (
                    f"HTTPRoute '{httproute_name}' was not found in namespace '{namespace}'. "
                    "Confirm the app install namespace matches where the pipeline applied the HTTPRoute, "
                    "or re-run the install / rollout so the route exists."
                ),
            )
    except ApiException as e:
        return None, "api_error", f"Error reading HTTPRoute: {e.reason}"
    except Exception as e:
        logger.error("Error reading HTTPRoute %s: %s", httproute_name, str(e), exc_info=True)
        return None, "api_error", f"Error reading HTTPRoute: {str(e)}"

    hostnames = (route.get("spec") or {}).get("hostnames") or []
    hostname = hostnames[0] if hostnames else None
    if not hostname:
        return (
            None,
            "no_hostname",
            (
                f"HTTPRoute '{httproute_name}' has no hostname configured. "
                "Please re-apply it via pipeline.yaml rollout."
            ),
        )
    return hostname, None, None


def resolve_ui_httproute_resource_name(
    component_name: str,
    component_dir: Optional[Path],
    stored_ui_httproute_name: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """
    Pick Kubernetes HTTPRoute metadata.name for sidebar UI.
    Returns (route_name, error_user_message). error set if cannot resolve.
    """
    from app.services.pipeline_parser import discover_catalog_httproutes, resolve_main_ui_httproute_name

    sn = (stored_ui_httproute_name or "").strip()
    if sn:
        return sn, None
    if not component_dir or not component_dir.is_dir():
        return None, "Component catalog directory not found."
    routes = discover_catalog_httproutes(component_dir)
    return resolve_main_ui_httproute_name(
        True, routes, None, None, install_context=False
    )


def read_ui_hostname_read_only(
    component_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    stored_ui_httproute_name: Optional[str],
    component_dir: Optional[Path],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Resolve route name (stored / single-catalog fallback) and read hostname from cluster.
    Same return shape as read_httproute_hostname_from_cluster.
    """
    route_name, err = resolve_ui_httproute_resource_name(
        component_name, component_dir, stored_ui_httproute_name
    )
    if err:
        return None, "not_found", err
    return read_httproute_hostname_from_cluster(
        component_name,
        namespace,
        cluster_api_url,
        cluster_token,
        httproute_name=route_name,
    )


def _create_kubeconfig(cluster_api_url: str, cluster_token: str) -> str:
    """Create a temporary kubeconfig file and return its path."""
    kubeconfig_content = f"""apiVersion: v1
kind: Config
clusters:
- cluster:
    server: {cluster_api_url}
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
    token: {cluster_token}
"""
    
    fd, kubeconfig_path = tempfile.mkstemp(suffix='.yaml', prefix='kubeconfig-')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(kubeconfig_content)
    except Exception:
        os.close(fd)
        raise
    
    return kubeconfig_path


def _run_kubectl_command(cmd: list, cluster_api_url: Optional[str], cluster_token: Optional[str]) -> Tuple[bool, str]:
    """Run a kubectl command with cluster credentials."""
    import subprocess

    kubeconfig_path = _create_kubeconfig(cluster_api_url or "", cluster_token or "")
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path
    
    try:
        full_cmd = ["kubectl"] + cmd
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=300
        )
        success = result.returncode == 0
        output = result.stdout + result.stderr
        return success, output
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:
        return False, str(e)
    finally:
        # Clean up temp kubeconfig
        try:
            if os.path.exists(kubeconfig_path):
                os.unlink(kubeconfig_path)
        except Exception:
            pass


def get_installed_gateway(
    cluster_api_url: str,
    cluster_token: str,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> Optional[Dict[str, Any]]:
    """
    Get information about the installed Gateway.

    Args:
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        namespace: Namespace where Gateway is installed (defaults to the
            admin-configured platform default namespace; requires `db` if omitted)
        db: Database session, only needed to resolve `namespace` when omitted

    Returns:
        Dictionary with gateway info (name, namespace, hostname_pattern) or None if not found
    """
    if namespace is None:
        if db is None:
            raise ValueError("get_installed_gateway requires either namespace or db")
        namespace = get_default_namespace(db)
    try:
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_api_url.rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_token
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        custom_api = client.CustomObjectsApi(api_client)
        
        # Try to find Gateway in the specified namespace
        try:
            gateways = custom_api.list_namespaced_custom_object(
                group="gateway.networking.k8s.io",
                version="v1",
                namespace=namespace,
                plural="gateways"
            )
            
            items = gateways.get("items", [])
            if items:
                # Use the first Gateway found
                gateway = items[0]
                metadata = gateway.get("metadata", {})
                spec = gateway.get("spec", {})
                
                # Extract hostname pattern from listeners
                hostname_pattern = None
                listeners = spec.get("listeners", [])
                for listener in listeners:
                    hostname = listener.get("hostname")
                    if hostname:
                        hostname_pattern = hostname
                        break
                
                return {
                    "name": metadata.get("name"),
                    "namespace": metadata.get("namespace", namespace),
                    "hostname_pattern": hostname_pattern
                }
        except ApiException as e:
            if e.status == 404:
                logger.warning(f"No Gateway found in namespace {namespace}")
            else:
                logger.error(f"Error listing Gateways: {e.reason} (status: {e.status})")
            return None
            
    except Exception as e:
        logger.error(f"Error getting Gateway: {str(e)}", exc_info=True)
        return None

    return None


def list_helm_release_services(
    namespace: str,
    release_name: str,
    cluster_api_url: str,
    cluster_token: str
) -> List[Dict[str, Any]]:
    """
    List all Services created by a Helm release.
    
    Args:
        namespace: Namespace where services are located
        release_name: Helm release name
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
    
    Returns:
        List of service dictionaries with name, ports, and labels
    """
    try:
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_api_url.rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_token
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        v1 = client.CoreV1Api(api_client)
        
        services_list = []
        
        try:
            services = v1.list_namespaced_service(namespace=namespace)
            for service in services.items:
                labels = service.metadata.labels or {}
                # Match by Helm release label
                if (labels.get("app.kubernetes.io/instance") == release_name or
                    labels.get("release") == release_name):
                    
                    # Extract port information
                    ports = []
                    if service.spec.ports:
                        for port in service.spec.ports:
                            ports.append({
                                "port": port.port,
                                "targetPort": port.target_port if port.target_port else port.port,
                                "protocol": port.protocol or "TCP",
                                "name": port.name if port.name else None
                            })
                    
                    services_list.append({
                        "name": service.metadata.name,
                        "ports": ports,
                        "labels": dict(labels) if labels else {}
                    })
        except ApiException as e:
            logger.warning(f"Error listing Services: {e.reason} (status: {e.status})")
            return []
        
        logger.info(f"Found {len(services_list)} services for Helm release {release_name} in namespace {namespace}")
        return services_list
        
    except Exception as e:
        logger.error(f"Error listing Services for Helm release: {str(e)}", exc_info=True)
        return []


def get_component_service(
    component_name: str,
    namespace: str,
    release_name: str,
    cluster_api_url: str,
    cluster_token: str
) -> Optional[Dict[str, Any]]:
    """
    Get Service information for a component after installation.
    
    Args:
        component_name: Name of the component
        namespace: Namespace where component is installed
        release_name: Helm release name
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
    
    Returns:
        Dictionary with service name and port, or None if not found
    """
    try:
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_api_url.rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_token
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        v1 = client.CoreV1Api(api_client)
        
        # Try to find Service by release name first (most common case)
        try:
            services = v1.list_namespaced_service(namespace=namespace)
            for service in services.items:
                labels = service.metadata.labels or {}
                # Match by Helm release label or service name
                if (labels.get("app.kubernetes.io/instance") == release_name or
                    labels.get("release") == release_name or
                    service.metadata.name == release_name or
                    service.metadata.name == component_name.lower()):
                    
                    # Get the first port
                    ports = service.spec.ports
                    if ports and len(ports) > 0:
                        port = ports[0].port
                        return {
                            "name": service.metadata.name,
                            "port": port
                        }
        except ApiException as e:
            logger.warning(f"Error listing Services: {e.reason} (status: {e.status})")
        
        # Fallback: try common service name patterns
        common_names = [release_name, component_name.lower(), f"{release_name}-service"]
        for service_name in common_names:
            try:
                service = v1.read_namespaced_service(name=service_name, namespace=namespace)
                ports = service.spec.ports
                if ports and len(ports) > 0:
                    port = ports[0].port
                    return {
                        "name": service.metadata.name,
                        "port": port
                    }
            except ApiException:
                continue
        
        logger.warning(f"Service not found for component {component_name} in namespace {namespace}")
        return None
        
    except Exception as e:
        logger.error(f"Error getting Service for component {component_name}: {str(e)}", exc_info=True)
        return None


def generate_hostname(
    component_name: str,
    namespace: str,
    domain_suffix: Optional[str] = None,
    gateway_hostname_pattern: Optional[str] = None
) -> str:
    """
    Generate hostname for HTTPRoute.
    
    Args:
        component_name: Name of the component
        namespace: Namespace where component is installed
        domain_suffix: Domain suffix (e.g., "example.com")
        gateway_hostname_pattern: Hostname pattern from Gateway (e.g., "*.example.com")
    
    Returns:
        Generated hostname (e.g., "openwebui.example.com" for wildcard pattern, or "openwebui.weaverai.io" for specific domain)
    """
    # Extract domain from gateway hostname pattern if provided
    is_wildcard = False
    if gateway_hostname_pattern:
        # Check if it's a wildcard pattern
        if gateway_hostname_pattern.startswith("*."):
            domain = gateway_hostname_pattern[2:]
            is_wildcard = True
        else:
            domain = gateway_hostname_pattern
    elif domain_suffix:
        domain = domain_suffix
    else:
        # Fallback to default
        domain = "example.com"
    
    # For wildcard patterns (e.g., *.example.com), hostname should be component-name.domain
    # For specific domains, use component-name.namespace.domain
    if is_wildcard:
        hostname = f"{component_name.lower()}.{domain}"
    else:
        hostname = f"{component_name.lower()}.{namespace}.{domain}"
    return hostname


def create_httproute_for_component(
    component_name: str,
    namespace: str,
    service_name: str,
    service_port: int,
    hostname: Optional[str] = None,
    gateway_name: str = "weaverai-gateway-fabric",
    gateway_namespace: Optional[str] = None,
    cluster_api_url: Optional[str] = None,
    cluster_token: Optional[str] = None,
    db: Optional[Session] = None,
) -> Tuple[bool, str]:
    """
    Create HTTPRoute resource for a component.

    Args:
        component_name: Name of the component
        namespace: Namespace where component is installed
        service_name: Name of the Service
        service_port: Port of the Service
        hostname: Optional hostname (if not provided, will be auto-generated)
        gateway_name: Name of the Gateway
        gateway_namespace: Namespace of the Gateway (defaults to the
            admin-configured platform default namespace; requires `db` if omitted)
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        db: Database session, only needed to resolve `gateway_namespace` when omitted

    Returns:
        Tuple[bool, str]: (success, message)
    """
    if gateway_namespace is None:
        if db is None:
            raise ValueError("create_httproute_for_component requires either gateway_namespace or db")
        gateway_namespace = get_default_namespace(db)
    try:
        # Check if Gateway exists - HTTPRoute depends on Gateway
        gateway_info = get_installed_gateway(cluster_api_url or "", cluster_token or "", gateway_namespace)
        if not gateway_info:
            error_msg = f"Gateway (kind: Gateway) is required for HTTPRoute but not found in namespace '{gateway_namespace}'. Please install Gateway-Fabric first."
            logger.error(error_msg)
            return False, error_msg
        
        # Use Gateway info
        gateway_name = gateway_info.get("name", gateway_name)
        gateway_namespace = gateway_info.get("namespace", gateway_namespace)
        
        # Get hostname if not provided
        if not hostname:
            hostname = generate_hostname(
                component_name,
                namespace,
                gateway_hostname_pattern=gateway_info.get("hostname_pattern")
            )
            logger.info(f"Generated hostname for {component_name}: {hostname}")
        
        # First, remove expose annotation from Service to prevent Kyverno from auto-generating HTTPRoute
        logger.info(f"Removing expose annotation from Service {service_name} to prevent Kyverno auto-generation")
        try:
            patch_cmd = ["patch", "service", service_name, "-n", namespace, 
                        "-p", '{"metadata":{"annotations":{"expose":null},"labels":{"expose":null}}}', 
                        "--type=merge"]
            _run_kubectl_command(patch_cmd, cluster_api_url, cluster_token)
            logger.info(f"Removed expose annotation from Service {service_name}")
        except Exception as e:
            logger.warning(f"Error removing expose annotation from Service (may not exist or already removed): {str(e)}")
        
        # Delete any existing HTTPRoute (especially Kyverno-generated ones) to avoid conflicts
        httproute_name = f"{component_name.lower()}-route"
        logger.info(f"Deleting any existing HTTPRoute {httproute_name} in namespace {namespace}")
        try:
            delete_cmd = ["delete", "httproutes", httproute_name, "-n", namespace, "--ignore-not-found=true"]
            _run_kubectl_command(delete_cmd, cluster_api_url, cluster_token)
            # Wait a moment for deletion to complete and Kyverno to stop managing it
            import time
            time.sleep(2)  # Give Kyverno time to stop managing the resource
        except Exception as e:
            logger.warning(f"Error deleting existing HTTPRoute (may not exist): {str(e)}")
        
        # Create HTTPRoute YAML
        httproute_yaml = {
            "apiVersion": "gateway.networking.k8s.io/v1",
            "kind": "HTTPRoute",
            "metadata": {
                "name": httproute_name,
                "namespace": namespace,
                "labels": {
                    "app": component_name.lower(),
                    "managed-by": "weaverai-platform",
                    "component": component_name.lower()
                },
                "annotations": {
                    # Prevent Kyverno from managing this HTTPRoute
                    "kyverno.io/skip": "true",
                    "policies.kyverno.io/autogen-controllers": "none",
                    "policies.kyverno.io/validation": "skip"
                }
            },
            "spec": {
                "parentRefs": [
                    {
                        "name": gateway_name,
                        "namespace": gateway_namespace,
                        "kind": "Gateway"
                    }
                ],
                "hostnames": [hostname],
                "rules": [
                    {
                        "matches": [
                            {
                                "path": {
                                    "type": "PathPrefix",
                                    "value": "/"
                                }
                            }
                        ],
                        "backendRefs": [
                            {
                                "name": service_name,
                                "port": service_port
                            }
                        ]
                    }
                ]
            }
        }

        # Write to temporary file
        fd, temp_file = tempfile.mkstemp(suffix='.yaml', prefix='httproute-')
        try:
            with os.fdopen(fd, 'w') as f:
                yaml.dump(httproute_yaml, f, default_flow_style=False, sort_keys=False)
            
            # Use replace instead of apply to ensure our version is used (not overwritten by Kyverno)
            # Try replace first (will create if doesn't exist)
            cmd = ["replace", "-f", temp_file, "-n", namespace]
            success, output = _run_kubectl_command(cmd, cluster_api_url, cluster_token)
            
            if not success and "not found" in output.lower():
                # Resource doesn't exist, create it
                logger.info("HTTPRoute doesn't exist, creating it")
                cmd = ["create", "-f", temp_file, "-n", namespace]
                success, output = _run_kubectl_command(cmd, cluster_api_url, cluster_token)
            
            # Verify the hostname was applied correctly
            if success:
                verify_cmd = ["get", "httproutes", httproute_name, "-n", namespace, "-o", "jsonpath={.spec.hostnames[0]}"]
                verify_success, verify_output = _run_kubectl_command(verify_cmd, cluster_api_url, cluster_token)
                if verify_success and verify_output.strip():
                    actual_hostname = verify_output.strip()
                    if actual_hostname != hostname:
                        logger.warning(f"Hostname mismatch! Expected: {hostname}, Actual: {actual_hostname}. Kyverno may have modified it.")
                        # Try to patch it to the correct hostname
                        patch_hostname_cmd = ["patch", "httproutes", httproute_name, "-n", namespace,
                                             f"-p={{\"spec\":{{\"hostnames\":[\"{hostname}\"]}}}}", "--type=merge"]
                        patch_success, patch_output = _run_kubectl_command(patch_hostname_cmd, cluster_api_url, cluster_token)
                        if patch_success:
                            logger.info(f"Patched HTTPRoute hostname to {hostname}")
                        else:
                            logger.warning(f"Failed to patch hostname: {patch_output}")
                    else:
                        logger.info(f"Verified HTTPRoute hostname is correct: {hostname}")
            
            if success:
                logger.info(f"Created HTTPRoute {httproute_name} for component {component_name} with hostname {hostname}")
                return True, f"HTTPRoute created successfully with hostname: {hostname}"
            else:
                logger.error(f"Failed to create HTTPRoute: {output}")
                return False, f"Failed to create HTTPRoute: {output}"
        finally:
            # Clean up temp file
            try:
                if os.path.exists(temp_file):
                    os.unlink(temp_file)
            except Exception:
                pass
                
    except Exception as e:
        logger.error(f"Error creating HTTPRoute for {component_name}: {str(e)}", exc_info=True)
        return False, f"Error creating HTTPRoute: {str(e)}"


def delete_httproute_for_component(
    component_name: str,
    namespace: str,
    cluster_api_url: Optional[str] = None,
    cluster_token: Optional[str] = None,
    httproute_name: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Delete HTTPRoute resource for a component.
    
    Args:
        component_name: Name of the component
        namespace: Namespace where HTTPRoute is installed
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        httproute_name: Optional explicit route name; default {component}-route
    
    Returns:
        Tuple[bool, str]: (success, message)
    """
    try:
        httproute_name = (httproute_name or "").strip() or f"{component_name.lower()}-route"
        
        logger.info(f"Deleting HTTPRoute {httproute_name} for component {component_name} in namespace {namespace}")
        
        # Delete HTTPRoute using kubectl
        cmd = ["delete", "httproutes", httproute_name, "-n", namespace, "--ignore-not-found=true"]
        success, output = _run_kubectl_command(cmd, cluster_api_url, cluster_token)
        
        if success or "not found" in output.lower():
            logger.info(f"HTTPRoute {httproute_name} deleted successfully or not found")
            return True, f"HTTPRoute {httproute_name} deleted successfully"
        else:
            logger.warning(f"Failed to delete HTTPRoute {httproute_name}: {output}")
            return False, f"Failed to delete HTTPRoute: {output}"
            
    except Exception as e:
        logger.error(f"Error deleting HTTPRoute for {component_name}: {str(e)}", exc_info=True)
        return False, f"Error deleting HTTPRoute: {str(e)}"
