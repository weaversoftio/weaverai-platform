from app.k8s_tls import K8S_VERIFY_SSL
import os
import tempfile
import logging
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any, Callable
from datetime import datetime
from sqlalchemy.orm import Session
from app import models
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)
from app.services.pipeline_parser import (
    parse_pipeline_yaml,
    parse_values_yaml,
    get_component_variables,
    get_pipeline_variables,
    substitute_variables_in_dict,
    UI_HTTPROUTE_NAME_VARIABLE,
    discover_catalog_httproutes,
    resolve_main_ui_httproute_name,
)
from app.services.task_executor import execute_task
from app.services.helm_release_cache import get_installed_releases
from app.services.credentials_link import catalog_default
import re
import yaml
import hashlib

from app.catalog_paths import get_catalog_root

# Top-level dirs under the catalog root that are not generic component categories.
# "_shared" holds catalog-wide assets (e.g. the shared MCP server chart) with no
# pipeline.yaml of their own, so it must never be listed as a selectable category.
CATALOG_NON_CATEGORY_TOP_LEVEL = frozenset({"gateway", "gpu-operator", "_shared", "skills"})


def get_component_category_dirs() -> Dict[str, Path]:
    """Category directory roots: immediate subdirs of the catalog root (excluding gateway, gpu-operator, etc.)."""
    root = get_catalog_root()
    if not root.exists():
        return {}
    out: Dict[str, Path] = {}
    for p in sorted(root.iterdir(), key=lambda x: x.name):
        if (
            p.is_dir()
            and not p.name.startswith(".")
            and p.name not in CATALOG_NON_CATEGORY_TOP_LEVEL
        ):
            out[p.name] = p
    return out


def _default_category_title(category_key: str) -> str:
    return " ".join(word.capitalize() for word in category_key.split("-"))


def _default_category_description(title: str) -> str:
    return f"Manage components for the {title} category."


def _read_category_folder_metadata(category_key: str, category_path: Path) -> Tuple[str, str, int]:
    """Load optional category.yaml for title, description, and sidebar order."""
    title = _default_category_title(category_key)
    description = _default_category_description(title)
    order = 1000
    meta_file = category_path / "category.yaml"
    if not meta_file.is_file():
        return title, description, order
    try:
        with open(meta_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if isinstance(data, dict):
            if data.get("title"):
                title = str(data["title"]).strip()
            if data.get("description"):
                description = str(data["description"]).strip()
            if data.get("order") is not None:
                try:
                    order = int(data["order"])
                except (TypeError, ValueError):
                    pass
    except Exception as exc:
        logger.warning("Failed to read %s: %s", meta_file, exc)
    return title, description, order


def list_component_categories_metadata() -> List[Dict[str, Any]]:
    """Keys, display titles, and descriptions derived from catalog folders and optional category.yaml."""
    rows: List[Tuple[int, str, str, str]] = []
    for key, path in get_component_category_dirs().items():
        title, description, order = _read_category_folder_metadata(key, path)
        rows.append((order, key, title, description))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [{"key": r[1], "title": r[2], "description": r[3]} for r in rows]


def _normalize_component_type(component_type: Optional[str]) -> str:
    if not component_type:
        return "components"
    return component_type.strip().lower()


def _categories_for_component_type(component_type: Optional[str]) -> List[str]:
    normalized = _normalize_component_type(component_type)
    category_dirs = get_component_category_dirs()
    keys = list(category_dirs.keys())

    if normalized in category_dirs:
        return [normalized]
    if normalized in ("components", "component", "generic", "all"):
        return keys
    if normalized == "common-bs":
        return [k for k in keys if k != "database"]
    if normalized == "databases-catalog":
        return ["database"] if "database" in category_dirs else []
    return []


def resolve_component_dir(component_name: str, component_type: Optional[str] = None) -> Optional[Path]:
    name = (component_name or "").strip().lower()
    if not name:
        return None

    if _normalize_component_type(component_type) == "gateway":
        gateway_dir = get_catalog_root() / "gateway" / name
        return gateway_dir if gateway_dir.exists() else None

    category_dirs = get_component_category_dirs()

    # Fallback: search within requested type categories.
    for category in _categories_for_component_type(component_type):
        candidate = category_dirs[category] / name
        if candidate.exists():
            return candidate

    # Final fallback: search all category roots.
    for category_dir in category_dirs.values():
        candidate = category_dir / name
        if candidate.exists():
            return candidate

    return None


def discover_components(component_type: Optional[str] = "components") -> List[Dict[str, Any]]:
    categories = _categories_for_component_type(component_type)
    components: List[Dict[str, str]] = []
    category_dirs = get_component_category_dirs()
    for category in categories:
        category_components = _discover_components_from_dir(category_dirs[category])
        for component in category_components:
            component["category"] = category
        components.extend(category_components)
    return components


def _discover_components_from_dir(components_dir: Path) -> List[Dict[str, Any]]:
    """
    Helper function to scan a directory for available components.
    
    Args:
        components_dir: Path to the components directory
    
    Returns:
        List of component info dictionaries
    """
    if not components_dir.exists():
        return []
    
    components = []
    
    # Scan for component directories
    for component_dir in components_dir.iterdir():
        try:
            if not component_dir.is_dir():
                continue
            
            component_name = component_dir.name
            
            # Check if pipeline.yaml exists
            pipeline_file = component_dir / "pipeline.yaml"
            if not pipeline_file.exists():
                continue
            
            # Find chart files (root and any subdirectory, e.g. dcs-django-chart/chart-dev.tgz)
            chart_files = sorted(component_dir.glob("**/chart-*.tgz"))
            version = None
            if chart_files:
                # Extract version from chart filename (chart-<version>.tgz)
                chart_name = chart_files[0].stem  # Remove .tgz extension
                match = re.search(r'chart-(.+)', chart_name)
                if match:
                    version = match.group(1)
            
            # Try to get description and logo from pipeline.yaml or README
            description = None
            logo = None
            credentials_default = None
            
            # First try to get description and logo from pipeline.yaml
            app_name = None
            try:
                pipeline_data = parse_pipeline_yaml(component_dir)
                # Check if there's an app_name in the pipeline metadata
                if "app_name" in pipeline_data:
                    app_name = pipeline_data["app_name"]
                # Check if there's a description in the pipeline metadata
                if "description" in pipeline_data:
                    description = pipeline_data["description"]
                # Check if there's a version in the pipeline metadata (fallback if no chart)
                if not version and "version" in pipeline_data:
                    version = pipeline_data["version"]
                credentials_default = catalog_default(pipeline_data.get("credentials_url"))
                # Check if there's a logo path in the pipeline metadata
                if "logo" in pipeline_data:
                    logo_path = pipeline_data["logo"]
                    # If logo is a relative path, make it relative to component directory
                    if logo_path and not logo_path.startswith(('http://', 'https://', '/')):
                        logo_file = component_dir / logo_path
                        if logo_file.exists():
                            # Return relative path from component directory
                            logo = logo_path
                        else:
                            # Logo path specified but file doesn't exist, generate one
                            logo = _generate_logo(component_name, component_dir)
                    elif logo_path:
                        # Absolute path or URL
                        logo = logo_path
                    else:
                        # Logo field exists but is empty, generate one
                        logo = _generate_logo(component_name, component_dir)
                else:
                    # No logo specified, generate one
                    logo = _generate_logo(component_name, component_dir)
            except Exception as e:
                # Log but continue - description and logo are optional
                import logging
                logging.warning(f"Error parsing pipeline.yaml for {component_name}: {str(e)}")
                # Generate logo even if pipeline parsing fails
                logo = _generate_logo(component_name, component_dir)
            
            # Fallback to README.md if no description in pipeline
            if not description:
                readme_path = component_dir / "README.md"
                if readme_path.exists():
                    try:
                        with open(readme_path, 'r') as f:
                            # Read first few lines as description
                            description = f.read(200).strip()
                    except:
                        pass
            
            components.append({
                "name": component_name,
                "app_name": app_name,
                "version": version,
                "description": description,
                "logo": logo,
                "credentials_url": credentials_default,
            })
        except Exception as e:
            # Skip components that cause errors but continue processing others
            import logging
            logging.warning(f"Error processing component {component_dir.name if component_dir.is_dir() else 'unknown'}: {str(e)}")
            continue
    
    return components


def _generate_logo(component_name: str, component_dir: Path) -> str:
    """
    Generate a logo SVG for a component if one doesn't exist.
    
    Args:
        component_name: Name of the component
        component_dir: Path to component directory
    
    Returns:
        Relative path to the generated logo file
    """
    # Create logos directory in component directory if it doesn't exist
    logos_dir = component_dir / "logos"
    logos_dir.mkdir(exist_ok=True)
    
    logo_file = logos_dir / "logo.svg"

    # A real logo may already sit at this path without the pipeline pointing at it:
    # keep it, only generate a placeholder when there is none.
    if logo_file.exists():
        return "logos/logo.svg"
    
    # Generate initials from component name
    words = component_name.replace('-', ' ').replace('_', ' ').split()
    if len(words) >= 2:
        initials = ''.join([w[0].upper() for w in words[:2]])
    else:
        initials = component_name[:2].upper() if len(component_name) >= 2 else component_name.upper()
    
    # Generate a consistent color based on component name hash
    name_hash = hashlib.md5(component_name.encode()).hexdigest()
    # Use first 6 hex digits for color
    color = f"#{name_hash[:6]}"
    
    # Create SVG logo
    svg_content = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <rect width="100" height="100" fill="{color}" rx="8"/>
  <text x="50" y="60" font-family="Arial, sans-serif" font-size="28" font-weight="bold" fill="white" text-anchor="middle">{initials}</text>
</svg>'''
    
    # Write logo file
    with open(logo_file, 'w') as f:
        f.write(svg_content)
    
    # Return relative path from component directory
    return "logos/logo.svg"


def discover_common_bs_components() -> List[Dict[str, str]]:
    """
    Scan the common-bs directory for available components.
    
    Returns:
        List of component info dictionaries
    """
    return discover_components("common-bs")


def discover_generic_components() -> List[Dict[str, str]]:
    """Discover all non-gateway components from generic catalog roots."""
    return discover_components("components")


def discover_gateway_components() -> List[Dict[str, str]]:
    """
    Scan the gateway directory for available components.

    Returns:
        List of component info dictionaries
    """
    gateway_dir = get_catalog_root() / "gateway"
    return _discover_components_from_dir(gateway_dir)


def get_common_bs_component_info(name: str) -> Optional[Dict[str, str]]:
    """
    Get information about a specific common-bs component.
    
    Args:
        name: Component name
    
    Returns:
        Component info dictionary or None if not found
    """
    components = discover_components("common-bs")
    for component in components:
        if component["name"].lower() == name.lower():
            return component
    return None


def get_generic_component_info(name: str) -> Optional[Dict[str, str]]:
    components = discover_generic_components()
    for component in components:
        if component["name"].lower() == name.lower():
            return component
    return None


def get_component_info(name: str, component_type: str = "components") -> Optional[Dict[str, str]]:
    normalized_type = _normalize_component_type(component_type)
    if normalized_type == "gateway":
        return get_gateway_component_info(name)
    if normalized_type in ("databases-catalog", "database"):
        return get_databases_catalog_component_info(name)
    return get_common_bs_component_info(name)


def get_component_variables_by_type(name: str, component_type: str = "components") -> Dict[str, Any]:
    normalized_type = _normalize_component_type(component_type)
    if normalized_type == "gateway":
        return get_gateway_component_variables(name)
    if normalized_type in ("databases-catalog", "database"):
        return get_databases_catalog_component_variables(name)
    return get_common_bs_component_variables(name)


def check_component_installed_by_type(
    api_client, component_name: str, component_type: str = "components", db: Optional[Session] = None
) -> bool:
    normalized_type = _normalize_component_type(component_type)
    if normalized_type == "gateway":
        return check_gateway_component_installed(api_client, component_name, db=db)
    if normalized_type in ("databases-catalog", "database"):
        return check_databases_catalog_component_installed(api_client, component_name, db=db)
    return check_common_bs_component_installed(api_client, component_name, db=db)


def get_gateway_component_info(name: str) -> Optional[Dict[str, str]]:
    """
    Get information about a specific gateway component.

    Args:
        name: Component name

    Returns:
        Component info dictionary or None if not found
    """
    components = discover_gateway_components()
    for component in components:
        if component["name"] == name:
            return component
    return None


def check_common_bs_component_installed(
    api_client,
    component_name: str,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> bool:
    """
    Check if a common-bs component is installed by looking for its Helm release.
    
    Args:
        api_client: Kubernetes API client
        component_name: Name of the component
        namespace: Optional namespace to check (if not provided, will get from pipeline.yaml)
    
    Returns:
        True if component is installed, False otherwise
    """
    from kubernetes import client
    
    try:
        # Get component info to extract RELEASE_NAME and NAMESPACE from pipeline.yaml
        component_dir = resolve_component_dir(component_name, "common-bs")
        
        if not component_dir or not component_dir.exists():
            return False
        
        # Parse pipeline.yaml to get default RELEASE_NAME and NAMESPACE
        pipeline_data = parse_pipeline_yaml(component_dir)
        vars_section = pipeline_data.get("vars", {})
        
        # Get RELEASE_NAME (default to component name lowercase)
        release_name = None
        if "RELEASE_NAME" in vars_section:
            release_def = vars_section["RELEASE_NAME"]
            if isinstance(release_def, dict) and "default" in release_def:
                release_name = release_def["default"]
            elif isinstance(release_def, str):
                release_name = release_def
        if not release_name:
            release_name = component_name.lower()
        
        # Get NAMESPACE (defaults to the admin-configured platform default namespace)
        if not namespace:
            if "NAMESPACE" in vars_section:
                namespace_def = vars_section["NAMESPACE"]
                if isinstance(namespace_def, dict) and "default" in namespace_def:
                    namespace = namespace_def["default"]
                elif isinstance(namespace_def, str):
                    namespace = namespace_def
            if not namespace:
                namespace = get_default_namespace(db) if db is not None else "platform"

        return release_name.lower() in get_installed_releases(api_client, namespace)

    except Exception as e:
        logger.warning(f"Error checking component {component_name} installation status: {str(e)}")
        return False


def check_gateway_component_installed(
    api_client,
    component_name: str,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> bool:
    """
    Check if a gateway component is installed by looking for its Helm release.

    Args:
        api_client: Kubernetes API client
        component_name: Name of the component
        namespace: Optional namespace to check (if not provided, will get from pipeline.yaml)

    Returns:
        True if component is installed, False otherwise
    """
    from kubernetes import client

    try:
        component_dir = get_catalog_root() / "gateway" / component_name

        if not component_dir.exists():
            return False

        pipeline_data = parse_pipeline_yaml(component_dir)
        vars_section = pipeline_data.get("vars", {})

        release_name = None
        if "RELEASE_NAME" in vars_section:
            release_def = vars_section["RELEASE_NAME"]
            if isinstance(release_def, dict) and "default" in release_def:
                release_name = release_def["default"]
            elif isinstance(release_def, str):
                release_name = release_def
        if not release_name:
            release_name = component_name.lower()

        if not namespace:
            if "NAMESPACE" in vars_section:
                namespace_def = vars_section["NAMESPACE"]
                if isinstance(namespace_def, dict) and "default" in namespace_def:
                    namespace = namespace_def["default"]
                elif isinstance(namespace_def, str):
                    namespace = namespace_def
            if not namespace:
                namespace = get_default_namespace(db) if db is not None else "platform"

        return release_name.lower() in get_installed_releases(api_client, namespace)
    except Exception as e:
        logger.warning(f"Error checking gateway component {component_name} installation status: {str(e)}")
        return False


def get_installed_components(db: Session) -> List[models.InfrastructureComponent]:
    """
    Get all installed components by checking Kubernetes (not database).
    Checks common-bs, databases-catalog, and gateway components.
    
    Args:
        db: Database session
    
    Returns:
        List of InfrastructureComponent models that are actually installed in Kubernetes
    """
    try:
        from app.services.cluster_service import get_current_cluster_info
        from kubernetes import client
        
        # Get all supported component types from filesystem
        all_generic_components = discover_generic_components()
        all_gateway = discover_gateway_components()
        all_components = all_generic_components + all_gateway
        
        # Check if cluster is connected
        cluster_info = get_current_cluster_info(db)
        if not cluster_info:
            # No cluster connected, return empty list (can't check Kubernetes)
            return []
        
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_info["api_url"].rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_info["token"]
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        
        # Check each component's installation status in Kubernetes
        installed_components = []
        for comp in all_components:
            component_name = comp["name"]
            is_installed = False
            
            # Check if it's a generic catalog or gateway component
            if any(c["name"] == component_name for c in all_generic_components):
                is_installed = check_common_bs_component_installed(api_client, component_name, db=db)
            elif any(c["name"] == component_name for c in all_gateway):
                is_installed = check_gateway_component_installed(api_client, component_name, db=db)
            
            if is_installed:
                # Component is installed in Kubernetes
                # Get or create database record (for metadata like namespace, installed_at)
                component = db.query(models.InfrastructureComponent).filter(
                    models.InfrastructureComponent.name == component_name
                ).first()
                
                if not component:
                    # Create a minimal record (status field won't be used, but keep for compatibility)
                    component = models.InfrastructureComponent(
                        name=component_name,
                        version=comp.get("version", ""),
                        description=comp.get("description"),
                        status="installed"  # For backward compatibility, but not used for checking
                    )
                    db.add(component)
                    db.commit()
                
                installed_components.append(component)
        
        return installed_components
        
    except Exception as e:
        logger.warning(f"Error getting installed components: {str(e)}")
        # Fallback: return empty list if Kubernetes check fails
        return []


def get_component_status(db: Session, name: str, component_type: str = "common-bs") -> Optional[str]:
    """
    Get the installation status of a component by checking Kubernetes.
    
    Args:
        db: Database session
        name: Component name
        component_type: Type of component ('common-bs', 'databases-catalog', or 'gateway')
    
    Returns:
        Status string ('installed', 'available', or None if not found)
    """
    # Check if component exists in filesystem
    component_info = None
    check_installed_func = None
    
    normalized_type = _normalize_component_type(component_type)

    if normalized_type == "gateway":
        component_info = get_gateway_component_info(name)
        check_installed_func = check_gateway_component_installed
    elif normalized_type in ("databases-catalog", "database"):
        component_info = get_databases_catalog_component_info(name)
        check_installed_func = check_databases_catalog_component_installed
    elif normalized_type in ("components", "component", "generic", "all"):
        # Generic lookup spans every category (including database); the
        # installed-check still resolves dirs via resolve_component_dir's fallback.
        component_info = get_generic_component_info(name)
        check_installed_func = check_common_bs_component_installed
    elif normalized_type in get_component_category_dirs() or normalized_type == "common-bs":
        component_info = get_common_bs_component_info(name)
        check_installed_func = check_common_bs_component_installed
    else:
        return None
    
    if not component_info:
        return None
    
    # Check installation status from Kubernetes (not database)
    try:
        from app.services.cluster_service import get_current_cluster_info
        from kubernetes import client
        
        cluster_info = get_current_cluster_info(db)
        if not cluster_info:
            # No cluster connected, check database for installation_state (ongoing operations)
            component = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == name
            ).first()
            if component and component.installation_state:
                # If there's an ongoing installation, return based on state
                if component.installation_state in ["installing", "pending"]:
                    return "installing"  # Special state for ongoing operations
            return "available"  # Default to available if no cluster
        
        # Configure Kubernetes client
        configuration = client.Configuration()
        configuration.host = cluster_info["api_url"].rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_info["token"]
        configuration.verify_ssl = K8S_VERIFY_SSL
        
        api_client = client.ApiClient(configuration)
        
        # Check if component is installed in Kubernetes
        installed = check_installed_func(api_client, name)
        
        if installed:
            return "installed"
        else:
            # Check if there's an ongoing installation in database
            component = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == name
            ).first()
            if component and component.installation_state in ["installing", "pending"]:
                return "installing"  # Special state for ongoing operations
            return "available"
            
    except Exception as e:
        logger.warning(f"Error checking component status for {name}: {str(e)}")
        # Fallback: check database for installation_state (ongoing operations)
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == name
        ).first()
        if component and component.installation_state in ["installing", "pending"]:
            return "installing"
        return "available"


def get_common_bs_component_variables(name: str) -> Dict[str, Any]:
    """
    Get all variables needed for a common-bs component installation.
    Combines variables from pipeline.yaml vars section and values.yaml.
    
    Args:
        name: Component name
    
    Returns:
        Dictionary with pipeline_vars, values_yaml, and has_ui
    """
    component_dir = resolve_component_dir(name, "common-bs")
    
    if not component_dir or not component_dir.exists():
        raise FileNotFoundError(f"Component '{name}' not found")
    
    return get_component_variables(component_dir)


def get_gateway_component_variables(name: str) -> Dict[str, Any]:
    """
    Get all variables needed for a gateway component installation.
    Combines variables from pipeline.yaml vars section and values.yaml.

    Args:
        name: Component name

    Returns:
        Dictionary with pipeline_vars, values_yaml, and has_ui
    """
    component_dir = get_catalog_root() / "gateway" / name

    if not component_dir.exists():
        raise FileNotFoundError(f"Component '{name}' not found")

    return get_component_variables(component_dir)


def discover_databases_catalog_components() -> List[Dict[str, str]]:
    """
    Scan the databases-catalog directory for available components.
    
    Returns:
        List of component info dictionaries
    """
    return discover_components("databases-catalog")


def get_databases_catalog_component_info(name: str) -> Optional[Dict[str, str]]:
    """
    Get information about a specific databases-catalog component.
    
    Args:
        name: Component name
    
    Returns:
        Component info dictionary or None if not found
    """
    components = discover_components("databases-catalog")
    for component in components:
        if component["name"].lower() == name.lower():
            return component
    return None


def check_databases_catalog_component_installed(
    api_client,
    component_name: str,
    namespace: Optional[str] = None,
    db: Optional[Session] = None,
) -> bool:
    """
    Check if a databases-catalog component is installed by looking for its Helm release.
    
    Args:
        api_client: Kubernetes API client
        component_name: Name of the component
        namespace: Optional namespace to check (if not provided, will get from pipeline.yaml)
    
    Returns:
        True if component is installed, False otherwise
    """
    from kubernetes import client
    
    try:
        # Get component info to extract RELEASE_NAME and NAMESPACE from pipeline.yaml
        component_dir = resolve_component_dir(component_name, "databases-catalog")
        
        if not component_dir or not component_dir.exists():
            return False
        
        # Parse pipeline.yaml to get default RELEASE_NAME and NAMESPACE
        pipeline_data = parse_pipeline_yaml(component_dir)
        vars_section = pipeline_data.get("vars", {})
        
        # Get RELEASE_NAME (default to component name lowercase)
        release_name = None
        if "RELEASE_NAME" in vars_section:
            release_def = vars_section["RELEASE_NAME"]
            if isinstance(release_def, dict) and "default" in release_def:
                release_name = release_def["default"]
            elif isinstance(release_def, str):
                release_name = release_def
        if not release_name:
            release_name = component_name.lower()
        
        # Get NAMESPACE (defaults to the admin-configured platform default namespace)
        if not namespace:
            if "NAMESPACE" in vars_section:
                namespace_def = vars_section["NAMESPACE"]
                if isinstance(namespace_def, dict) and "default" in namespace_def:
                    namespace = namespace_def["default"]
                elif isinstance(namespace_def, str):
                    namespace = namespace_def
            if not namespace:
                namespace = get_default_namespace(db) if db is not None else "platform"

        return release_name.lower() in get_installed_releases(api_client, namespace)
        
    except Exception as e:
        logger.warning(f"Error checking databases-catalog component {component_name} installation status: {str(e)}")
        return False


def get_databases_catalog_component_variables(name: str) -> Dict[str, Any]:
    """
    Get all variables needed for a databases-catalog component installation.
    Combines variables from pipeline.yaml vars section and values.yaml.
    
    Args:
        name: Component name
    
    Returns:
        Dictionary with pipeline_vars, values_yaml, and has_ui
    """
    component_dir = resolve_component_dir(name, "databases-catalog")
    
    if not component_dir or not component_dir.exists():
        raise FileNotFoundError(f"Component '{name}' not found")
    
    return get_component_variables(component_dir)


# --- Pipeline execution moved to pipeline_execution_service.py; re-exported for backward compatibility. ---
from app.services.pipeline_execution_service import (  # noqa: E402
    execute_pipeline_yaml,
    execute_yaml_file_rollout,
    _compute_weaverai_platform_origin,
    _prepare_variables,
    _create_values_file,
    _set_nested_value,
)


def finalize_component_install_database(
    db: Session,
    component_name: str,
    component_type: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, Any],
) -> None:
    """
    Update InfrastructureComponent and sync httproute_hostname after a successful install pipeline.
    Used by install_component and by allow_reinstall paths that only run execute_pipeline_yaml.
    """
    component_info = get_component_info(component_name, component_type)
    if not component_info:
        logger.warning("finalize_component_install_database: component %s not found", component_name)
        return

    vars_with_ui = dict(variables or {})
    ui_hr_raw = vars_with_ui.pop(UI_HTTPROUTE_NAME_VARIABLE, None)
    ui_hr = ui_hr_raw.strip() if isinstance(ui_hr_raw, str) and ui_hr_raw.strip() else None

    install_variables = vars_with_ui
    namespace = install_variables.get("NAMESPACE") or get_default_namespace(db)

    component_existing = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()
    if ui_hr is None and component_existing and (component_existing.ui_httproute_name or "").strip():
        ui_hr = (component_existing.ui_httproute_name or "").strip()

    component_dir = resolve_component_dir(component_name, component_type)
    if ui_hr is None and component_dir:
        try:
            has_ui_flag = bool(parse_pipeline_yaml(component_dir).get("has_ui"))
            discovered = discover_catalog_httproutes(component_dir)
            ui_hr, _ = resolve_main_ui_httproute_name(
                has_ui_flag, discovered, None, None, install_context=True
            )
        except Exception:
            pass

    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()

    if component:
        component.installed_at = datetime.utcnow()
        component.version = component_info.get("version", "")
        if namespace:
            component.namespace = namespace
        if ui_hr is not None:
            component.ui_httproute_name = ui_hr
        existing_variables = dict(component.install_variables_json or {})
        component.install_variables_json = {**existing_variables, **install_variables}
    else:
        component = models.InfrastructureComponent(
            name=component_name,
            version=component_info.get("version", ""),
            description=component_info.get("description"),
            status="installed",
            namespace=namespace,
            installed_at=datetime.utcnow(),
            ui_httproute_name=ui_hr,
            install_variables_json=install_variables,
        )
        db.add(component)

    db.commit()

    try:
        component_vars = get_component_variables_by_type(component_name, component_type)
        has_ui = component_vars.get("has_ui", False)
        if (
            has_ui
            and component
            and (component.ui_httproute_name or "").strip()
        ):
            from app.services.httproute_service import read_httproute_hostname_from_cluster

            hn, err_kind, err_detail = read_httproute_hostname_from_cluster(
                component_name,
                namespace,
                cluster_api_url,
                cluster_token,
                httproute_name=(component.ui_httproute_name or "").strip(),
            )
            if hn and not err_kind:
                component.httproute_hostname = hn
                db.commit()
            elif err_kind:
                logger.warning(
                    "Post-install HTTPRoute hostname sync failed for %s: %s",
                    component_name,
                    err_detail,
                )
    except Exception as e:
        logger.error(
            "Error during post-install UI setup for %s: %s",
            component_name,
            str(e),
            exc_info=True,
        )


def load_persisted_install_variables(db: Session, component_name: str) -> Dict[str, Any]:
    """Effective variables from this component's last successful install/upgrade, if any."""
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()
    if component and component.install_variables_json:
        return dict(component.install_variables_json)
    return {}


def resolve_installed_namespace(
    api_client, component_name: str, component_type: str = "components", db: Optional[Session] = None
) -> str:
    """
    Resolve the namespace where a component is actually installed, without relying on a DB row.
    Tries the pipeline.yaml NAMESPACE default (if that namespace exists), then label-selector pod
    discovery across all namespaces. Falls back to the pipeline default or the admin-configured
    platform default namespace (or the literal "platform" when no `db` is reachable).
    """
    from kubernetes import client

    ns_default = None
    component_dir = resolve_component_dir(component_name, component_type)
    if component_dir and component_dir.exists():
        try:
            vars_section = parse_pipeline_yaml(component_dir).get("vars", {})
            namespace_def = vars_section.get("NAMESPACE")
            if isinstance(namespace_def, dict) and "default" in namespace_def:
                ns_default = namespace_def["default"]
            elif isinstance(namespace_def, str):
                ns_default = namespace_def
        except Exception:
            pass

    v1 = client.CoreV1Api(api_client)

    if ns_default:
        try:
            v1.read_namespace(name=ns_default)
            return ns_default
        except Exception:
            pass

    for selector in (
        f"app.kubernetes.io/instance={component_name}",
        f"app.kubernetes.io/name={component_name}",
        f"app={component_name}",
        f"release={component_name}",
    ):
        try:
            pods = v1.list_pod_for_all_namespaces(label_selector=selector)
            if pods.items:
                return pods.items[0].metadata.namespace
        except Exception:
            continue

    return ns_default or (get_default_namespace(db) if db is not None else "platform")


def get_component_or_reconcile(
    db: Session, name: str, component_type: str = "components"
) -> Optional[models.InfrastructureComponent]:
    """
    Return the InfrastructureComponent row for ``name``, lazily reconciling it from cluster
    state when missing or incomplete. Handles components installed out-of-band (via Helm) or
    surviving a DB reset, where the release exists in Kubernetes but the DB row was never written.

    Returns the (possibly newly created) row, or None if the component is genuinely not present.
    """
    row = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == name
    ).first()
    # Fast path: namespace is the "populated" signal every lifecycle action gates on.
    if row and row.namespace:
        return row

    try:
        from app.services.cluster_service import get_current_cluster_info
        from kubernetes import client

        cluster_info = get_current_cluster_info(db)
        if not cluster_info:
            return row  # can't reconcile offline

        configuration = client.Configuration()
        configuration.host = cluster_info["api_url"].rstrip('/')
        configuration.api_key_prefix['authorization'] = 'Bearer'
        configuration.api_key['authorization'] = cluster_info["token"]
        configuration.verify_ssl = False
        api_client = client.ApiClient(configuration)

        if not check_component_installed_by_type(api_client, name, component_type, db=db):
            return row  # genuinely not installed -> caller 404s

        namespace = resolve_installed_namespace(api_client, name, component_type, db=db)
        finalize_component_install_database(
            db, name, component_type,
            cluster_info["api_url"], cluster_info["token"],
            {"NAMESPACE": namespace},
        )
    except Exception as e:
        logger.warning("Reconcile failed for %s (%s): %s", name, component_type, str(e))
        return row

    return db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == name
    ).first()


def install_component(
    db: Session,
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    component_type: str = "components",
    log_callback: Optional[Callable[[str], None]] = None  # Callback for real-time log streaming
) -> Tuple[bool, str, Optional[str]]:
    """
    Install a component by executing its YAML pipeline.
    
    Args:
        db: Database session
        component_name: Name of the component
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        variables: Dictionary of variable values
        component_type: Type of component ('common-bs' or 'databases-catalog')
    
    Returns:
        Tuple[bool, str, Optional[str]]: (success, message/logs, service_account_token)
    """
    import logging
    logger = logging.getLogger(__name__)
    
    try:
        logger.info(f"install_component called: {component_name}, type: {component_type}")
        
        # Get component info based on generic type mapping.
        logger.info(f"Getting component info for {component_name} (type: {component_type})")
        component_info = get_component_info(component_name, component_type)
        
        if not component_info:
            logger.error(f"Component '{component_name}' not found")
            return False, f"Component '{component_name}' not found", None
        
        logger.info(f"Component found: {component_name}, version: {component_info.get('version')}")
        
        # Check if already installed by checking Kubernetes (not database)
        try:
            from app.services.cluster_service import get_current_cluster_info
            from kubernetes import client
            
            cluster_info = get_current_cluster_info(db)
            if cluster_info:
                # Configure Kubernetes client
                configuration = client.Configuration()
                configuration.host = cluster_info["api_url"].rstrip('/')
                configuration.api_key_prefix['authorization'] = 'Bearer'
                configuration.api_key['authorization'] = cluster_info["token"]
                configuration.verify_ssl = K8S_VERIFY_SSL
                
                api_client = client.ApiClient(configuration)
                
                # Check if already installed based on component type
                is_installed = check_component_installed_by_type(api_client, component_name, component_type, db=db)
                
                if is_installed:
                    logger.warning(f"Component '{component_name}' is already installed in Kubernetes")
                    return False, f"Component '{component_name}' is already installed", None
        except Exception as e:
            logger.warning(f"Could not check if component is installed: {str(e)}, continuing with installation")
        
        logger.info(f"Executing install pipeline for {component_name}")
        install_variables = dict(variables or {})
        ui_hr_raw = install_variables.pop(UI_HTTPROUTE_NAME_VARIABLE, None)
        ui_hr = ui_hr_raw.strip() if isinstance(ui_hr_raw, str) and ui_hr_raw.strip() else None

        # Execute install pipeline (never pass internal UI route key to Helm/tasks)
        success, logs, service_account_token = execute_pipeline_yaml(
            component_name=component_name,
            pipeline_type="install",
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            variables=install_variables,
            component_type=component_type,
            log_callback=log_callback,
            db=db,
        )
        
        logger.info(f"Pipeline execution completed for {component_name}, success: {success}")
    except Exception as e:
        logger.error(f"Error installing component {component_name}: {str(e)}", exc_info=True)
        return False, f"Error installing component: {str(e)}", None
    
    if success:
        finalize_component_install_database(
            db,
            component_name,
            component_type,
            cluster_api_url,
            cluster_token,
            dict(variables or {}),
        )
        try:
            component_vars = get_component_variables_by_type(component_name, component_type)
            if component_vars.get("has_ui"):
                logger.info(
                    "Component %s has UI; HTTPRoute must come from pipeline YAML.",
                    component_name,
                )
                logs += "\n✓ Component has UI. External URL uses HTTPRoute applied by the install pipeline."
        except Exception:
            pass

        return True, logs, service_account_token
    else:
        return False, logs, None


def uninstall_component(
    db: Session,
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Optional[Dict[str, str]] = None,
    component_type: str = "components"
) -> Tuple[bool, str]:
    """
    Uninstall a component by executing its YAML pipeline.
    
    Args:
        db: Database session
        component_name: Name of the component
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        variables: Optional dictionary of variable values
        component_type: Type of component ('common-bs' or 'databases-catalog')
    
    Returns:
        Tuple[bool, str]: (success, message/logs)
    """
    # Check if component exists and has resources deployed (installed, pending, or failed).
    # Reconcile from cluster state so out-of-band installs (no DB row) can still be uninstalled.
    component = get_component_or_reconcile(db, component_name, component_type)

    if not component:
        return False, f"Component '{component_name}' not found"
    
    # Check if component is installed in Kubernetes
    installed_in_k8s = False
    try:
        from app.services.cluster_service import get_current_cluster_info
        from kubernetes import client
        
        cluster_info = get_current_cluster_info(db)
        if cluster_info:
            # Configure Kubernetes client
            configuration = client.Configuration()
            configuration.host = cluster_info["api_url"].rstrip('/')
            configuration.api_key_prefix['authorization'] = 'Bearer'
            configuration.api_key['authorization'] = cluster_info["token"]
            configuration.verify_ssl = K8S_VERIFY_SSL
            
            api_client = client.ApiClient(configuration)
            installed_in_k8s = check_component_installed_by_type(api_client, component_name, component_type, db=db)
    except Exception as e:
        logger.warning(f"Could not check if component is installed in Kubernetes: {str(e)}")
    
    # Allow uninstall if:
    # 1. Component is installed in Kubernetes, OR
    # 2. Installation state is "failed" or "pending" (stuck installations), OR
    # 3. Installation state is "installing" (force uninstall)
    can_uninstall = (
        installed_in_k8s or
        component.installation_state in ["failed", "pending", "installing"]
    )
    
    if not can_uninstall:
        return False, f"Component '{component_name}' is not installed and has no pending resources to clean up"
    
    # Record uninstall start time
    from datetime import datetime
    component.uninstall_started_at = datetime.utcnow()
    component.uninstall_logs = ""
    component.uninstall_error = None
    db.commit()
    
    # Use stored namespace from database if available, otherwise use variables
    uninstall_variables = variables.copy() if variables else {}
    namespace = component.namespace
    if namespace and "NAMESPACE" not in uninstall_variables:
        uninstall_variables["NAMESPACE"] = namespace
        logger.info(f"Using stored namespace '{namespace}' for uninstall of {component_name}")
    
    # Check if component has UI and delete HTTPRoute if needed
    cleanup_logs = ""
    try:
        from app.services.httproute_service import delete_httproute_for_component
        
        component_vars = get_component_variables_by_type(component_name, component_type)
        has_ui = component_vars.get("has_ui", False)
        
        if has_ui:
            logger.info(f"Component {component_name} has UI, deleting HTTPRoute...")
            cleanup_logs += f"\nDeleting HTTPRoute for {component_name}...\n"
            
            if not namespace:
                # Try to get namespace from variables
                namespace = uninstall_variables.get("NAMESPACE") or get_default_namespace(db)
            
            httproute_success, httproute_message = delete_httproute_for_component(
                component_name=component_name,
                namespace=namespace,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                httproute_name=component.ui_httproute_name,
            )
            
            if httproute_success:
                logger.info(f"HTTPRoute deleted successfully: {httproute_message}")
                cleanup_logs += f"✓ HTTPRoute deleted successfully\n"
                # Clear HTTPRoute hostname from database
                component.httproute_hostname = None
                component.ui_httproute_name = None
                db.commit()
            else:
                logger.warning(f"Failed to delete HTTPRoute: {httproute_message}")
                cleanup_logs += f"⚠ HTTPRoute deletion warning: {httproute_message}\n"
                # Don't fail uninstall if HTTPRoute deletion fails - continue with pipeline
    except Exception as e:
        logger.error(f"Error deleting HTTPRoute for {component_name}: {str(e)}", exc_info=True)
        cleanup_logs += f"⚠ Error deleting HTTPRoute: {str(e)}\n"
        # Don't fail uninstall if HTTPRoute deletion fails - continue with pipeline
    
    # Execute uninstall pipeline
    success, logs, _ = execute_pipeline_yaml(
        component_name=component_name,
        pipeline_type="uninstall",
        cluster_api_url=cluster_api_url,
        cluster_token=cluster_token,
        variables=uninstall_variables,
        component_type=component_type,
        db=db,
    )
    
    # Combine cleanup logs with pipeline logs
    full_logs = cleanup_logs + "\n" + logs if cleanup_logs else logs
    
    # Record uninstall completion and logs (include cleanup logs)
    component.uninstall_completed_at = datetime.utcnow()
    component.uninstall_logs = full_logs
    if not success:
        component.uninstall_error = full_logs[:500] if full_logs else "Uninstall failed"
    
    if success:
        # Update database record - clear all installation state but keep logs
        # Don't update status field - it's now checked from Kubernetes
        component.installed_at = None
        component.installation_state = None
        component.installation_progress = 0
        # Keep installation_logs for historical reference
        # component.installation_logs = None
        component.installation_error = None
        component.installation_started_at = None
        component.installation_completed_at = None
        component.httproute_hostname = None
        component.ui_httproute_name = None
        db.commit()
        return True, full_logs
    else:
        db.commit()
        return False, full_logs
