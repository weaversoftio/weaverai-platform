import copy
import threading
import yaml
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
import re

# Internal key passed through install variables; stripped before pipeline execution.
UI_HTTPROUTE_NAME_VARIABLE = "__UI_HTTPROUTE_NAME__"


def resolve_main_ui_httproute_name(
    has_ui: bool,
    catalog_routes: List[Dict[str, Any]],
    request_pick: Optional[str],
    stored_pick: Optional[str],
    *,
    install_context: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Decide which HTTPRoute metadata.name is the main UI (sidebar iframe) route.

    Returns (chosen_name, error_message). error_message is set when the caller
    should reject the operation (e.g. HTTP 400 on install) or surface a user-facing error.

    Operators are never asked to set internal field names; errors refer to choosing
    the main UI route in the install dialog.

    install_context: True for install API — allows has_ui with zero catalog routes (explicit
    pick only). False for sidebar hostname sync — requires catalog routes or stored name.
    """
    if not has_ui:
        return None, None

    routes = catalog_routes or []
    req = (request_pick or "").strip()
    sto = (stored_pick or "").strip()
    valid = {r["name"] for r in routes if isinstance(r.get("name"), str)}

    if len(routes) == 0:
        if install_context:
            chosen = req or sto
            return (chosen if chosen else None), None
        if sto:
            return sto, None
        return (
            None,
            "No HTTPRoute manifests found in the component catalog. "
            "Use an install pipeline that applies HTTPRoute YAML, or choose the main UI route when installing.",
        )

    if len(routes) == 1:
        name = routes[0].get("name")
        if isinstance(name, str) and name.strip():
            return name.strip(), None
        return None, "Invalid HTTPRoute catalog entry (missing route name)."

    # Multiple routes: require an explicit choice (request or stored from a prior install).
    chosen = req or sto
    if not chosen:
        return (
            None,
            "This component defines multiple HTTPRoutes; set the main UI route on the service "
            "app page (Change UI Path), or reinstall and choose a route in the install dialog.",
        )
    if chosen not in valid:
        return (
            None,
            f"Main UI route must be one of: {', '.join(sorted(valid))}",
        )
    return chosen, None


def discover_catalog_httproutes(component_dir: Path) -> List[Dict[str, Any]]:
    """
    Scan component catalog for all YAML documents with kind HTTPRoute.
    Returns list of {name, hostnames, source_file} (paths relative to component_dir, posix).
    """
    if not component_dir or not component_dir.is_dir():
        return []
    seen: set = set()
    out: List[Dict[str, Any]] = []
    for pattern in ("**/*.yaml", "**/*.yml"):
        for path in sorted(component_dir.glob(pattern)):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(component_dir).as_posix()
            except ValueError:
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for doc in yaml.safe_load_all(f):
                        if not isinstance(doc, dict):
                            continue
                        if doc.get("kind") != "HTTPRoute":
                            continue
                        meta = doc.get("metadata") or {}
                        name = meta.get("name")
                        if not isinstance(name, str):
                            continue
                        name = name.strip()
                        if not name or name.startswith("$") or "${" in name:
                            continue
                        spec = doc.get("spec") or {}
                        raw_hosts = spec.get("hostnames") or []
                        if not isinstance(raw_hosts, list):
                            raw_hosts = []
                        hostnames = [h for h in raw_hosts if isinstance(h, str)]
                        key = (name, rel)
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append({"name": name, "hostnames": hostnames, "source_file": rel})
            except Exception:
                continue
    return out


def install_pipeline_applies_httproute_yaml(component_dir: Path) -> bool:
    """True if install pipeline applies any *httproute.yaml (pipeline-owned HTTPRoute)."""
    try:
        pipeline_data = parse_pipeline_yaml(component_dir)
    except (FileNotFoundError, ValueError, OSError):
        return False
    for task in pipeline_data.get("install") or []:
        if task.get("task") != "apply_yaml":
            continue
        f = task.get("file") or ""
        if isinstance(f, str) and (f == "httproute.yaml" or f.endswith("/httproute.yaml")):
            return True
    return False


def get_primary_httproute_resource_name(component_dir: Path, component_name: str) -> str:
    """
    Name of the first HTTPRoute in httproute.yaml (for UI hostname sync).
    Uses the first document with kind HTTPRoute and a non-templated metadata.name.
    """
    fallback = f"{(component_name or '').strip().lower()}-route"
    httproute_file = component_dir / "httproute.yaml"
    if not httproute_file.exists():
        return fallback
    try:
        with open(httproute_file, "r", encoding="utf-8") as f:
            for doc in yaml.safe_load_all(f):
                if not isinstance(doc, dict):
                    continue
                if doc.get("kind") != "HTTPRoute":
                    continue
                meta = doc.get("metadata") or {}
                n = meta.get("name")
                if not isinstance(n, str):
                    continue
                n = n.strip()
                if not n or n.startswith("$") or "${" in n:
                    continue
                return n
    except Exception:
        pass
    return fallback


# path -> ((mtime_ns, size), parsed). Catalog pipelines are re-read on every list/status call;
# the stamp makes edits (and catalog volume updates) show up immediately. Callers get a deep
# copy because they mutate the result.
_pipeline_cache: Dict[str, Tuple[Tuple[int, int], Dict[str, Any]]] = {}
_pipeline_cache_lock = threading.Lock()


def parse_pipeline_yaml(component_dir: Path) -> Dict[str, Any]:
    """
    Parse pipeline.yaml file for a component.
    
    Args:
        component_dir: Path to component directory
    
    Returns:
        Dictionary with pipeline structure including vars, install, and uninstall tasks
    """
    pipeline_file = component_dir / "pipeline.yaml"
    
    if not pipeline_file.exists():
        raise FileNotFoundError(f"pipeline.yaml not found in {component_dir}")

    st = pipeline_file.stat()
    key = str(pipeline_file)
    stamp = (st.st_mtime_ns, st.st_size)
    with _pipeline_cache_lock:
        hit = _pipeline_cache.get(key)
    if hit and hit[0] == stamp:
        return copy.deepcopy(hit[1])

    with open(pipeline_file, 'r') as f:
        pipeline_data = yaml.safe_load(f)
    
    if not pipeline_data:
        raise ValueError(f"pipeline.yaml is empty or invalid in {component_dir}")

    with _pipeline_cache_lock:
        _pipeline_cache[key] = (stamp, pipeline_data)
    return copy.deepcopy(pipeline_data)


def parse_values_yaml(component_dir: Path) -> Optional[Dict[str, Any]]:
    """
    Parse values.yaml file for a component if it exists.
    
    Args:
        component_dir: Path to component directory
    
    Returns:
        Dictionary with values structure or None if file doesn't exist
    """
    values_file = component_dir / "values.yaml"
    
    if not values_file.exists():
        return None
    
    with open(values_file, 'r') as f:
        values_data = yaml.safe_load(f)
    
    return values_data or {}


def get_pipeline_variables(pipeline_data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """
    Extract variable definitions from pipeline.yaml vars section.
    
    Args:
        pipeline_data: Parsed pipeline.yaml data
    
    Returns:
        Dictionary mapping variable names to their definitions
    """
    vars_section = pipeline_data.get("vars", {})
    return vars_section


def get_derived_variables(pipeline_data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """
    Extract optional derived_vars from pipeline.yaml.

    Each entry maps a target variable name to:
      - template: string with $VAR references
      - when_empty: bool (default True) — only set if target is unset
      - requires: list of var names that must be non-empty
    """
    derived = pipeline_data.get("derived_vars", {})
    return derived if isinstance(derived, dict) else {}


def extract_variables_from_values(values_data: Dict[str, Any], prefix: str = "") -> Dict[str, Any]:
    """
    Recursively extract all keys from values.yaml to create a flat structure
    for the form. Returns a nested structure that can be used to build the form.
    
    Args:
        values_data: Parsed values.yaml data
        prefix: Current key prefix for nested structures
    
    Returns:
        Dictionary with all keys and their current values
    """
    result = {}
    
    for key, value in values_data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        
        if isinstance(value, dict):
            # Recursively process nested dictionaries
            nested = extract_variables_from_values(value, full_key)
            result.update(nested)
        else:
            # Leaf value - add to result
            result[full_key] = {
                "value": value,
                "type": _infer_type(value)
            }
    
    return result


def _infer_type(value: Any) -> str:
    """Infer input type from value"""
    if isinstance(value, bool):
        return "boolean"
    elif isinstance(value, int):
        return "number"
    elif isinstance(value, float):
        return "number"
    elif isinstance(value, list):
        return "array"
    elif isinstance(value, dict):
        return "object"
    else:
        return "string"


def get_component_variables(component_dir: Path) -> Dict[str, Any]:
    """
    Get all variables needed for a component installation.
    Combines variables from pipeline.yaml vars section and values.yaml.
    
    Args:
        component_dir: Path to component directory
    
    Returns:
        Dictionary with:
        - pipeline_vars: Variables from pipeline.yaml vars section
        - values_yaml: Raw values.yaml content as string (if exists)
        - has_ui: Boolean indicating if component has a web UI
    """
    pipeline_data = parse_pipeline_yaml(component_dir)
    pipeline_vars = get_pipeline_variables(pipeline_data)
    has_ui = pipeline_data.get("has_ui", False)
    # auto_install (default True): when False, the common-bs bootstrap skips this
    # component (it stays available for manual install via the UI/API).
    auto_install = pipeline_data.get("auto_install", True)
    
    values_file = component_dir / "values.yaml"
    values_yaml = None
    if values_file.exists():
        with open(values_file, 'r') as f:
            values_yaml = f.read()
    
    return {
        "pipeline_vars": pipeline_vars,
        "values_yaml": values_yaml,
        "has_ui": has_ui,
        "auto_install": auto_install,
    }


def get_gateway_response_headers_config(component_dir: Path) -> Dict[str, Any]:
    """
    Read and validate optional gateway response-header overrides from pipeline.yaml.

    Expected shape:
      gateway_response_headers:
        remove: ["X-Frame-Options"]
        set:
          - name: "Content-Security-Policy"
            value: "frame-ancestors 'self' https://example.com;"
        add: []

    Returns normalized dict with keys: remove, set, add.
    Raises ValueError for invalid schema.
    """
    pipeline_data = parse_pipeline_yaml(component_dir)
    raw = pipeline_data.get("gateway_response_headers") or {}
    if raw == {}:
        return {"remove": [], "set": [], "add": []}
    if not isinstance(raw, dict):
        raise ValueError("pipeline.yaml 'gateway_response_headers' must be an object")

    def _validate_header_list(value: Any, field_name: str) -> List[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError(f"pipeline.yaml gateway_response_headers.{field_name} must be a list")
        out: List[str] = []
        for i, item in enumerate(value):
            if not isinstance(item, str):
                raise ValueError(
                    f"pipeline.yaml gateway_response_headers.{field_name}[{i}] must be a string"
                )
            name = item.strip()
            if not name:
                raise ValueError(
                    f"pipeline.yaml gateway_response_headers.{field_name}[{i}] cannot be empty"
                )
            out.append(name)
        return out

    def _validate_name_value_list(value: Any, field_name: str) -> List[Dict[str, str]]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError(f"pipeline.yaml gateway_response_headers.{field_name} must be a list")
        out: List[Dict[str, str]] = []
        for i, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValueError(
                    f"pipeline.yaml gateway_response_headers.{field_name}[{i}] must be an object"
                )
            raw_name = item.get("name")
            raw_value = item.get("value")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ValueError(
                    f"pipeline.yaml gateway_response_headers.{field_name}[{i}].name must be a non-empty string"
                )
            if not isinstance(raw_value, str):
                raise ValueError(
                    f"pipeline.yaml gateway_response_headers.{field_name}[{i}].value must be a string"
                )
            out.append({"name": raw_name.strip(), "value": raw_value})
        return out

    return {
        "remove": _validate_header_list(raw.get("remove"), "remove"),
        "set": _validate_name_value_list(raw.get("set"), "set"),
        "add": _validate_name_value_list(raw.get("add"), "add"),
    }


def substitute_variables(text: str, variables: Dict[str, str]) -> str:
    """
    Substitute variables in a string (e.g., "$VAR_NAME" or "${VAR_NAME}").
    
    Args:
        text: String with variable references
        variables: Dictionary mapping variable names to values
    
    Returns:
        String with variables substituted
    """
    def replace_var(match):
        var_name = match.group(1)
        return variables.get(var_name, match.group(0))
    
    # Match $VAR_NAME or ${VAR_NAME}
    pattern = r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?'
    return re.sub(pattern, replace_var, text)


def substitute_variables_in_dict(data: Dict[str, Any], variables: Dict[str, str]) -> Dict[str, Any]:
    """
    Recursively substitute variables in a dictionary.
    
    Args:
        data: Dictionary that may contain variable references
        variables: Dictionary mapping variable names to values
    
    Returns:
        Dictionary with variables substituted
    """
    result: Dict[str, Any] = {}

    for key, value in data.items():
        if isinstance(value, str):
            result[key] = substitute_variables(value, variables)
        elif isinstance(value, dict):
            result[key] = substitute_variables_in_dict(value, variables)
        elif isinstance(value, list):
            result[key] = [
                substitute_variables_in_dict(item, variables) if isinstance(item, dict)
                else substitute_variables(item, variables) if isinstance(item, str)
                else item
                for item in value
            ]
        else:
            result[key] = value
    
    return result

