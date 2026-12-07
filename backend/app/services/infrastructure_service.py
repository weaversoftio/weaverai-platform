"""
Service for managing infrastructure component installation.
"""
import os
import subprocess
import logging
import tempfile
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

# Component configuration mapping (same as in cluster_service.py)
# Only Gateway-Fabric, mayastor, and MetalLB are infrastructure components
COMPONENT_CONFIG = {
    "Gateway-Fabric": {
        "helm_release": "nginx-gateway-fabric",
        "label_selector": "app.kubernetes.io/name=nginx-gateway-fabric"
    },
    "mayastor": {
        "helm_release": "mayastor",
        "label_selector": "openebs.io/release=mayastor"
    },
    "MetalLB": {
        "helm_release": "metallb",
        "label_selector": "app.kubernetes.io/name=metallb"
    }
}

# API / UI names -> Installation/core subdirectory names
_CORE_SUBDIR = {
    "MetalLB": "metalb",
    "Gateway-Fabric": "gateway",
    "mayastor": "mayastore",
}


def _core_component_dir(infra_dir: Path, component_name: str) -> Path:
    return infra_dir / _CORE_SUBDIR.get(component_name, component_name)


def get_infrastructure_components_list() -> List[Dict[str, Any]]:
    """
    Return hardcoded list of infrastructure components.
    Only Gateway-Fabric, mayastor, and MetalLB are infrastructure components.
    These must be installed pre-install weaverai (before the main platform).
    
    Returns:
        List of component dictionaries with name and directory path
    """
    # Hardcoded list - Installation folder is not included in the image
    components = [
        {"name": "Gateway-Fabric", "directory": None},
        {"name": "mayastor", "directory": None},
        {"name": "MetalLB", "directory": None}
    ]
    
    logger.info(f"Returning {len(components)} hardcoded infrastructure components")
    return components


def check_component_installed(
    api_client: client.ApiClient,
    component_name: str,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> bool:
    """
    Check if a component is installed by looking for pods with the component's label selector.

    Args:
        api_client: Kubernetes API client
        component_name: Name of the component
        namespace: Namespace to check (defaults to the admin-configured platform
            default namespace; requires `db` if omitted)
        db: Database session, only needed to resolve `namespace` when omitted

    Returns:
        True if component is installed, False otherwise
    """
    if namespace is None:
        if db is None:
            raise ValueError("check_component_installed requires either namespace or db")
        namespace = get_default_namespace(db)
    config_data = COMPONENT_CONFIG.get(component_name)
    if not config_data:
        return False
    
    label_selector = config_data["label_selector"]
    v1 = client.CoreV1Api(api_client)
    
    try:
        pods = v1.list_namespaced_pod(namespace=namespace, label_selector=label_selector)
        return len(pods.items) > 0
    except ApiException:
        return False
    except Exception as e:
        logger.warning(f"Error checking component {component_name}: {str(e)}")
        return False


def get_infrastructure_components_with_status(
    api_client: client.ApiClient,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> List[Dict[str, Any]]:
    """
    Get list of all infrastructure components with their installation status.

    Args:
        api_client: Kubernetes API client
        namespace: Namespace to check (defaults to the admin-configured platform
            default namespace; requires `db` if omitted)
        db: Database session, only needed to resolve `namespace` when omitted

    Returns:
        List of component dictionaries with name and installed status
    """
    if namespace is None:
        if db is None:
            raise ValueError("get_infrastructure_components_with_status requires either namespace or db")
        namespace = get_default_namespace(db)
    components = get_infrastructure_components_list()

    result = []
    for comp in components:
        component_name = comp["name"]
        installed = check_component_installed(api_client, component_name, namespace)
        
        result.append({
            "name": component_name,
            "installed": installed,
            "directory": comp["directory"]
        })
    
    return result


def install_infrastructure_component(
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    namespace: Optional[str] = None,
    variables: Optional[Dict[str, str]] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """
    Install a single infrastructure component using the installation script logic.

    Args:
        component_name: Name of the component to install
        cluster_api_url: Kubernetes API URL
        cluster_token: Kubernetes authentication token
        namespace: Namespace to install into (defaults to the admin-configured
            platform default namespace; requires `db` if omitted)
        variables: Optional dictionary of variable values for configuration
        db: Database session, only needed to resolve `namespace` when omitted

    Returns:
        Dictionary with success status and message
    """
    if namespace is None:
        if db is None:
            raise ValueError("install_infrastructure_component requires either namespace or db")
        namespace = get_default_namespace(db)
    # Path from backend/app/services/infrastructure_service.py to backend/Installation/core
    base_path = Path(__file__).parent.parent.parent  # Go up to backend/
    infra_dir = base_path / "Installation" / "core"
    component_dir = _core_component_dir(infra_dir, component_name)

    if not component_dir.exists():
        return {
            "success": False,
            "message": f"Component directory not found: {component_dir}"
        }
    
    # Map component names to installation functions
    # Only Gateway-Fabric, mayastor, and MetalLB are infrastructure components
    install_functions = {
        "Gateway-Fabric": _install_gateway_fabric,
        "mayastor": _install_mayastor,
        "MetalLB": _install_metallb
    }
    
    install_func = install_functions.get(component_name)
    if not install_func:
        return {
            "success": False,
            "message": f"No installation function for component: {component_name}"
        }
    
    try:
        # Set up kubectl context temporarily
        # We'll use environment variables and kubectl commands
        result = install_func(component_dir, cluster_api_url, cluster_token, namespace, variables or {})
        return result
    except Exception as e:
        logger.error(f"Error installing {component_name}: {str(e)}", exc_info=True)
        return {
            "success": False,
            "message": f"Error installing {component_name}: {str(e)}"
        }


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


def _run_kubectl_command(cmd: List[str], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Run a kubectl command with cluster credentials."""
    kubeconfig_path = _create_kubeconfig(cluster_api_url, cluster_token)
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


def _run_helm_command(cmd: List[str], cluster_api_url: str, cluster_token: str, cwd: Optional[str] = None) -> Tuple[bool, str]:
    """Run a helm command with cluster credentials."""
    kubeconfig_path = _create_kubeconfig(cluster_api_url, cluster_token)
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path
    
    try:
        full_cmd = ["helm"] + cmd
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            env=env,
            cwd=cwd,
            timeout=600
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


def _wait_for_pods(
    label_selector: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout: str = "300s"
) -> Tuple[bool, str]:
    """Wait for pods with a label selector to be ready."""
    cmd = [
        "wait",
        "--for=condition=Ready",
        f"pods",
        f"-l={label_selector}",
        f"-n={namespace}",
        f"--timeout={timeout}"
    ]
    return _run_kubectl_command(cmd, cluster_api_url, cluster_token)


def _substitute_yaml_variables(file_path: Path, variables: Dict[str, Any]) -> str:
    """
    Substitute variables in a YAML file using template placeholders.
    
    Args:
        file_path: Path to YAML file
        variables: Dictionary of variable values
    
    Returns:
        Path to temporary file with substituted content
    """
    import re
    
    with open(file_path, 'r') as f:
        content = f.read()
    
    # Replace template placeholders {{VARIABLE_NAME}} (double braces)
    for var_name, var_value in variables.items():
        placeholder = f"{{{{{var_name}}}}}"
        content = content.replace(placeholder, str(var_value))
    
    # Also replace $VARIABLE_NAME or ${VARIABLE_NAME} patterns
    def replace_var(match):
        var_name = match.group(1)
        return variables.get(var_name, match.group(0))
    
    pattern = r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?'
    content = re.sub(pattern, replace_var, content)
    
    # Write to temporary file
    fd, temp_file = tempfile.mkstemp(suffix='.yaml', prefix=f'{file_path.stem}-')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(content)
        return temp_file
    except Exception:
        os.close(fd)
        raise


def _install_metallb(
    component_dir: Path,
    cluster_api_url: str,
    cluster_token: str,
    namespace: str,
    variables: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """Install MetalLB component."""
    from app.services.infrastructure_variables import (
        get_default_value,
        validate_infrastructure_variables
    )
    
    variables = variables or {}
    
    # Validate variables
    is_valid, error_msg = validate_infrastructure_variables("MetalLB", variables)
    if not is_valid:
        return {"success": False, "message": error_msg}
    
    # Get defaults and merge with provided variables
    ip_range = variables.get("ip_address_range") or get_default_value("MetalLB", "ip_address_range")
    interface = variables.get("interface") or get_default_value("MetalLB", "interface")
    
    chart = component_dir / "metallb-0.15.2.tgz"
    values = component_dir / "values-metallb.yaml"
    ippool = component_dir / "metallb-addresspool.yaml"
    
    if not chart.exists() or not values.exists() or not ippool.exists():
        return {
            "success": False,
            "message": f"Missing required files for MetalLB"
        }
    
    # Install via helm
    cmd = [
        "upgrade", "--install", "metallb", str(chart),
        "-n", namespace,
        "-f", str(values),
        "--create-namespace"
    ]
    success, output = _run_helm_command(cmd, cluster_api_url, cluster_token, cwd=str(component_dir))
    if not success:
        return {"success": False, "message": f"Helm install failed: {output}"}
    
    # Wait for pods
    _wait_for_pods("app=metallb,component=controller", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=metallb,component=speaker", namespace, cluster_api_url, cluster_token)
    
    # Substitute variables in IPAddressPool YAML
    substitution_vars = {
        "METALLB_IP_RANGE": ip_range,
        "METALLB_INTERFACE": interface
    }
    temp_ippool = _substitute_yaml_variables(ippool, substitution_vars)
    
    try:
        # Apply IPAddressPool
        cmd = ["apply", "-f", temp_ippool, "-n", namespace]
        success, output = _run_kubectl_command(cmd, cluster_api_url, cluster_token)
        if not success:
            return {"success": False, "message": f"Failed to apply IPAddressPool: {output}"}
    finally:
        # Clean up temp file
        try:
            if os.path.exists(temp_ippool):
                os.unlink(temp_ippool)
        except Exception:
            pass
    
    return {"success": True, "message": "MetalLB installed successfully"}


def _install_gateway_fabric(
    component_dir: Path,
    cluster_api_url: str,
    cluster_token: str,
    namespace: str,
    variables: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """Install Gateway Fabric component."""
    from app.services.infrastructure_variables import (
        get_default_value,
        validate_infrastructure_variables
    )
    import yaml
    
    variables = variables or {}
    
    # Validate variables
    is_valid, error_msg = validate_infrastructure_variables("Gateway-Fabric", variables)
    if not is_valid:
        return {"success": False, "message": error_msg}
    
    # Get defaults and merge with provided variables
    domain_suffix = variables.get("domain_suffix") or get_default_value("Gateway-Fabric", "domain_suffix")
    gateway_hostname = variables.get("gateway_hostname") or (f"*.{domain_suffix}" if domain_suffix else get_default_value("Gateway-Fabric", "gateway_hostname"))
    gateway_lb_ip = variables.get("gateway_lb_ip") or get_default_value("Gateway-Fabric", "gateway_lb_ip")
    
    chart = component_dir / "nginx-gateway-fabric-1.5.1.tgz"
    values = component_dir / "values.yaml"
    gateway = component_dir / "gateway.yaml"
    cert = component_dir / "wildcard-certificate.yaml"
    
    if not chart.exists() or not values.exists() or not gateway.exists():
        return {"success": False, "message": "Missing required files for Gateway-Fabric"}
    
    # Substitute variables in values.yaml
    temp_values = None
    if values.exists():
        with open(values, 'r') as f:
            values_content = f.read()
        
        # Replace loadBalancerIP
        if gateway_lb_ip:
            values_content = values_content.replace(
                'loadBalancerIP: "192.0.2.20"',
                f'loadBalancerIP: "{gateway_lb_ip}"'
            )
            # Also handle other formats
            import re
            values_content = re.sub(
                r'loadBalancerIP:\s*"[^"]*"',
                f'loadBalancerIP: "{gateway_lb_ip}"',
                values_content
            )
        
        # Write to temp file
        fd, temp_values = tempfile.mkstemp(suffix='.yaml', prefix='values-')
        try:
            with os.fdopen(fd, 'w') as f:
                f.write(values_content)
        except Exception:
            os.close(fd)
            raise
    
    # Install via helm
    cmd = [
        "upgrade", "--install", "nginx-gateway-fabric", str(chart),
        "-n", namespace,
        "-f", temp_values or str(values),
        "--create-namespace"
    ]
    success, output = _run_helm_command(cmd, cluster_api_url, cluster_token, cwd=str(component_dir))
    
    # Clean up temp values file
    if temp_values and os.path.exists(temp_values):
        try:
            os.unlink(temp_values)
        except Exception:
            pass
    
    if not success:
        return {"success": False, "message": f"Helm install failed: {output}"}
    
    # Wait for pods
    _wait_for_pods("app.kubernetes.io/name=nginx-gateway-fabric", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app.kubernetes.io/name=nginx-gateway", namespace, cluster_api_url, cluster_token)
    
    # Apply certificate if exists
    if cert.exists():
        cmd = ["apply", "-f", str(cert), "-n", namespace]
        _run_kubectl_command(cmd, cluster_api_url, cluster_token)
    
    # Substitute variables in gateway.yaml
    substitution_vars = {
        "GATEWAY_HOSTNAME": gateway_hostname
    }
    temp_gateway = _substitute_yaml_variables(gateway, substitution_vars)
    
    try:
        # Apply gateway
        cmd = ["apply", "-f", temp_gateway, "-n", namespace]
        success, output = _run_kubectl_command(cmd, cluster_api_url, cluster_token)
        if not success:
            return {"success": False, "message": f"Failed to apply Gateway: {output}"}
    finally:
        # Clean up temp file
        try:
            if os.path.exists(temp_gateway):
                os.unlink(temp_gateway)
        except Exception:
            pass
    
    return {"success": True, "message": "Gateway-Fabric installed successfully"}


def _install_mayastor(
    component_dir: Path,
    cluster_api_url: str,
    cluster_token: str,
    namespace: str,
    variables: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """Install Mayastor component."""
    chart = component_dir / "mayastor-2.9.3.tgz"
    values = component_dir / "values-mayastor.yaml"
    sc = component_dir / "mayastor-sc-3rep.yaml"
    pools = component_dir / "diskpools.yaml"
    
    if not chart.exists() or not values.exists() or not sc.exists() or not pools.exists():
        return {"success": False, "message": "Missing required files for mayastor"}
    
    # Install via helm
    cmd = [
        "upgrade", "--install", "mayastor", str(chart),
        "-n", namespace,
        "-f", str(values),
        "--create-namespace"
    ]
    success, output = _run_helm_command(cmd, cluster_api_url, cluster_token, cwd=str(component_dir))
    if not success:
        return {"success": False, "message": f"Helm install failed: {output}"}
    
    # Wait for pods
    _wait_for_pods("app=mayastor-etcd", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=mayastor-agent-core", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=mayastor-agent-ha", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=openebs-mayastor-diskpool", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=openebs-mayastor-io-engine", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=openebs-csi-driver-controller", namespace, cluster_api_url, cluster_token)
    _wait_for_pods("app=openebs-csi-driver-node", namespace, cluster_api_url, cluster_token)
    
    # Apply diskpools
    cmd = ["apply", "-f", str(pools), "-n", namespace]
    _run_kubectl_command(cmd, cluster_api_url, cluster_token)
    
    # Apply storage class
    cmd = ["apply", "-f", str(sc)]
    _run_kubectl_command(cmd, cluster_api_url, cluster_token)
    
    return {"success": True, "message": "mayastor installed successfully"}
