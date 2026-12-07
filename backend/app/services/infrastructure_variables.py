"""
Define configurable variables for infrastructure components.
This makes the platform environment-agnostic by allowing users to configure
environment-specific values during cluster setup.
"""
from typing import Dict, Any, Optional, Tuple

# Default values (fallback if not provided)
DEFAULT_DOMAIN_SUFFIX = "example.com"
DEFAULT_METALLB_IP_RANGE = "192.0.2.20-192.0.2.25"
DEFAULT_GATEWAY_LB_IP = "192.0.2.20"
DEFAULT_METALLB_INTERFACE = "eth0"
DEFAULT_GATEWAY_HOSTNAME = f"*.{DEFAULT_DOMAIN_SUFFIX}"

# Infrastructure component variable definitions
INFRASTRUCTURE_VARIABLES: Dict[str, Dict[str, Dict[str, Any]]] = {
    "Gateway-Fabric": {
        "gateway_hostname": {
            "description": "Gateway hostname pattern (e.g., *.example.com)",
            "default": DEFAULT_GATEWAY_HOSTNAME,
            "required": False
        },
        "gateway_lb_ip": {
            "description": "LoadBalancer IP for Gateway service (must be within MetalLB range)",
            "default": DEFAULT_GATEWAY_LB_IP,
            "required": False
        },
        "domain_suffix": {
            "description": "Domain suffix for hostname generation (e.g., example.com)",
            "default": DEFAULT_DOMAIN_SUFFIX,
            "required": False
        }
    },
    "MetalLB": {
        "ip_address_range": {
            "description": "IP address range for MetalLB pool (e.g., 192.0.2.20-192.0.2.25)",
            "default": DEFAULT_METALLB_IP_RANGE,
            "required": False
        },
        "interface": {
            "description": "Network interface for L2Advertisement (e.g., eth0)",
            "default": DEFAULT_METALLB_INTERFACE,
            "required": False
        }
    },
    "Headlamp": {
        "hostname": {
            "description": "Hostname for Headlamp HTTPRoute (optional, auto-generated if not provided)",
            "default": None,
            "required": False
        }
    }
}


def get_infrastructure_variables(component_name: str) -> Dict[str, Dict[str, Any]]:
    """
    Get variable definitions for an infrastructure component.
    
    Args:
        component_name: Name of the infrastructure component
    
    Returns:
        Dictionary mapping variable names to their definitions
    """
    return INFRASTRUCTURE_VARIABLES.get(component_name, {})


def get_all_infrastructure_variables() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    Get all infrastructure variable definitions.
    
    Returns:
        Dictionary mapping component names to their variable definitions
    """
    return INFRASTRUCTURE_VARIABLES


def get_default_value(component_name: str, variable_name: str) -> Optional[str]:
    """
    Get default value for an infrastructure variable.
    
    Args:
        component_name: Name of the infrastructure component
        variable_name: Name of the variable
    
    Returns:
        Default value or None if not found
    """
    component_vars = INFRASTRUCTURE_VARIABLES.get(component_name, {})
    var_def = component_vars.get(variable_name, {})
    return var_def.get("default")


def validate_infrastructure_variables(
    component_name: str,
    variables: Dict[str, str]
) -> Tuple[bool, Optional[str]]:
    """
    Validate infrastructure variables for a component.
    
    Args:
        component_name: Name of the infrastructure component
        variables: Dictionary of variable values
    
    Returns:
        Tuple[bool, Optional[str]]: (is_valid, error_message)
    """
    component_vars = INFRASTRUCTURE_VARIABLES.get(component_name, {})
    
    # Check required variables
    for var_name, var_def in component_vars.items():
        if var_def.get("required", False) and var_name not in variables:
            return False, f"Required variable '{var_name}' is missing for {component_name}"
    
    # Validate IP range format for MetalLB
    if component_name == "MetalLB" and "ip_address_range" in variables:
        ip_range = variables["ip_address_range"]
        import re
        if not re.match(r'^\d+\.\d+\.\d+\.\d+-\d+\.\d+\.\d+\.\d+$', ip_range):
            return False, f"Invalid IP range format: {ip_range}. Expected format: X.X.X.X-X.X.X.X"
    
    # Validate IP format for Gateway LB IP
    if component_name == "Gateway-Fabric" and "gateway_lb_ip" in variables:
        lb_ip = variables["gateway_lb_ip"]
        import re
        if not re.match(r'^\d+\.\d+\.\d+\.\d+$', lb_ip):
            return False, f"Invalid IP address format: {lb_ip}. Expected format: X.X.X.X"
    
    return True, None
