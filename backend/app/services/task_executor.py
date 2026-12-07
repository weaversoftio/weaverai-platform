import subprocess
import os
import re
import sys
import tempfile
import tarfile
import shutil
import time
import threading
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any, Callable, TYPE_CHECKING
import yaml
from kubernetes import client, config
from kubernetes.client.rest import ApiException

from app.services.archive_utils import safe_extract_tar
from app.services.platform_settings_service import get_default_namespace

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _merge_response_header_filter(
    existing_filters: Any,
    header_ops: Dict[str, Any],
) -> list:
    """Merge/append ResponseHeaderModifier filter while preserving other filters."""
    filters = existing_filters if isinstance(existing_filters, list) else []
    response_filter = None
    for f in filters:
        if (
            isinstance(f, dict)
            and f.get("type") == "ResponseHeaderModifier"
            and isinstance(f.get("responseHeaderModifier"), dict)
        ):
            response_filter = f
            break
    if response_filter is None:
        response_filter = {
            "type": "ResponseHeaderModifier",
            "responseHeaderModifier": {},
        }
        filters.append(response_filter)

    modifier = response_filter["responseHeaderModifier"]
    if header_ops.get("remove"):
        existing_remove = modifier.get("remove")
        if not isinstance(existing_remove, list):
            existing_remove = []
        for header_name in header_ops["remove"]:
            if header_name not in existing_remove:
                existing_remove.append(header_name)
        modifier["remove"] = existing_remove

    for op_key in ("set", "add"):
        if header_ops.get(op_key):
            existing = modifier.get(op_key)
            if not isinstance(existing, list):
                existing = []
            existing.extend(header_ops[op_key])
            modifier[op_key] = existing

    return filters


def _apply_gateway_response_headers_to_httproute_yaml(
    yaml_content: str,
    component_dir: Path,
    variables: Optional[Dict[str, str]] = None,
) -> Tuple[str, Dict[str, Any], bool]:
    """
    Inject HTTPRoute ResponseHeaderModifier filters from pipeline.yaml config.
    No-op if config is absent.
    """
    from app.services.pipeline_parser import (
        get_gateway_response_headers_config,
        substitute_variables,
    )

    try:
        header_cfg = get_gateway_response_headers_config(component_dir)
    except Exception:
        # Keep rollout resilient; parser validation errors are surfaced in task logs
        raise

    vars_map = variables or {}
    resolved_cfg: Dict[str, Any] = {"remove": [], "set": [], "add": []}
    for header_name in header_cfg.get("remove") or []:
        if isinstance(header_name, str):
            resolved_cfg["remove"].append(substitute_variables(header_name, vars_map).strip())
    for op in ("set", "add"):
        for item in header_cfg.get(op) or []:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name", "")
            raw_value = item.get("value", "")
            resolved_cfg[op].append(
                {
                    "name": substitute_variables(str(raw_name), vars_map).strip(),
                    "value": substitute_variables(str(raw_value), vars_map),
                }
            )

    has_ops = bool(
        resolved_cfg.get("remove") or resolved_cfg.get("set") or resolved_cfg.get("add")
    )
    if not has_ops:
        return yaml_content, resolved_cfg, False

    docs = list(yaml.safe_load_all(yaml_content))
    changed = False
    for doc in docs:
        if not isinstance(doc, dict) or doc.get("kind") != "HTTPRoute":
            continue
        spec = doc.setdefault("spec", {})
        rules = spec.get("rules")
        if not isinstance(rules, list):
            continue
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            rule["filters"] = _merge_response_header_filter(rule.get("filters"), resolved_cfg)
            changed = True

    if not changed:
        return yaml_content, resolved_cfg, False

    return yaml.safe_dump_all(docs, default_flow_style=False, sort_keys=False), resolved_cfg, True


def _execute_task_inner(
    task: Dict[str, Any],
    variables: Dict[str, str],
    cluster_api_url: str,
    cluster_token: str,
    component_dir: Path,
    log_callback: Optional[Callable[[str], None]] = None,
    db: Optional["Session"] = None,
) -> Tuple[bool, str]:
    """
    Execute a single pipeline task.
    
    Args:
        task: Task definition from pipeline.yaml
        variables: Dictionary of variable values
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        component_dir: Path to component directory
    
    Returns:
        Tuple[bool, str]: (success, output/logs)
    """
    task_type = task.get("task")
    
    if not task_type:
        return False, "Task type not specified"
    
    # Substitute variables in task parameters
    from app.services.pipeline_parser import substitute_variables_in_dict
    task_params = substitute_variables_in_dict(task, variables)
    
    try:
        if task_type == "ensure_namespace":
            return _execute_ensure_namespace(task_params, cluster_api_url, cluster_token)
        elif task_type == "create_kubeconfig_secret":
            return _execute_create_kubeconfig_secret(task_params, cluster_api_url, cluster_token)
        elif task_type == "apply_yaml":
            return _execute_apply_yaml(task_params, cluster_api_url, cluster_token, component_dir, variables)
        elif task_type == "apply_chart":
            return _execute_apply_chart(task_params, cluster_api_url, cluster_token, component_dir, variables, log_callback)
        elif task_type == "rollout":
            return _execute_rollout(task_params, cluster_api_url, cluster_token)
        elif task_type == "get_service_account_token":
            return _execute_get_service_account_token(task_params, cluster_api_url, cluster_token)
        elif task_type == "create_service_account":
            return _execute_create_service_account(task_params, cluster_api_url, cluster_token)
        elif task_type == "create_cluster_role_binding":
            return _execute_create_cluster_role_binding(task_params, cluster_api_url, cluster_token)
        elif task_type == "delete_secret":
            return _execute_delete_secret(task_params, cluster_api_url, cluster_token)
        elif task_type == "delete_release":
            return _execute_delete_release(task_params, cluster_api_url, cluster_token)
        elif task_type == "exec_command":
            return _execute_exec_command(task, cluster_api_url, cluster_token, component_dir, variables, log_callback)
        elif task_type == "keycloak_bootstrap":
            return _execute_keycloak_bootstrap(task_params, cluster_api_url, cluster_token, log_callback, db=db)
        elif task_type == "keycloak_register_client":
            return _execute_keycloak_register_client(task_params, cluster_api_url, cluster_token, log_callback, db=db)
        else:
            return False, f"Unknown task type: {task_type}"
    except Exception as e:
        return False, f"Error executing task {task_type}: {str(e)}"


# Tasks that can add/remove/upgrade a Helm release (exec_command may run helm).
_RELEASE_CHANGING_TASKS = {"apply_chart", "delete_release", "exec_command"}


def execute_task(
    task: Dict[str, Any],
    variables: Dict[str, str],
    cluster_api_url: str,
    cluster_token: str,
    component_dir: Path,
    log_callback: Optional[Callable[[str], None]] = None,
    db: Optional["Session"] = None,
) -> Tuple[bool, str]:
    """Execute a single pipeline task (see _execute_task_inner)."""
    try:
        return _execute_task_inner(
            task, variables, cluster_api_url, cluster_token, component_dir, log_callback, db
        )
    finally:
        if task.get("task") in _RELEASE_CHANGING_TASKS:
            from app.services import app_health
            from app.services.helm_release_cache import invalidate

            invalidate()
            app_health.invalidate()


def _execute_ensure_namespace(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Ensure namespace exists, create if it doesn't"""
    namespace = task_params.get("namespace")
    
    if not namespace:
        return False, "Namespace not specified for ensure_namespace task"
    
    # Set kubeconfig environment
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    # Check if namespace exists
    check_cmd = ["kubectl", "get", "namespace", namespace]
    try:
        result = subprocess.run(
            check_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env
        )
        
        if result.returncode == 0:
            return True, f"Namespace '{namespace}' already exists"
    except Exception:
        pass  # Continue to create if check fails
    
    # Create namespace if it doesn't exist
    create_cmd = ["kubectl", "create", "namespace", namespace]
    try:
        result = subprocess.run(
            create_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env
        )
        
        if result.returncode == 0:
            return True, f"Namespace '{namespace}' created successfully"
        else:
            # Check if namespace was created by another process (race condition)
            if "AlreadyExists" in result.stderr or "already exists" in result.stderr.lower():
                return True, f"Namespace '{namespace}' already exists"
            return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_apply_yaml(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str, component_dir: Path, variables: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    """Execute kubectl apply -f or delete -f command with variable substitution"""
    file_path = task_params.get("file")
    namespace = task_params.get("namespace")
    delete = task_params.get("delete", False)
    
    if not file_path:
        return False, "File path not specified for apply_yaml task"
    
    # Check if there's an updated YAML file from the form (stored in variables with key pattern)
    # The execute_pipeline_yaml function creates temp files and stores mappings
    # For now, we'll check if the file exists in component_dir first, then use temp if available
    filename = Path(file_path).name
    
    # Resolve relative paths relative to component directory
    if not os.path.isabs(file_path):
        file_path = str(component_dir / file_path)
    
    file_path_obj = Path(file_path)
    
    # Check if there's a temporary file for this YAML (created from form updates)
    # Look for pattern: variables might contain the temp file path
    # We'll use a different approach: check if file exists, if not check temp location
    actual_file_path = file_path
    temp_file = None
    source_file = file_path_obj
    header_cfg = None
    headers_applied = False
    
    # Check if there's an updated YAML file from the form (stored in variables)
    filename = Path(file_path).name
    updated_file_key = f"_YAML_FILE_{filename}"
    
    # If there's an updated version from the form, use it
    if variables and updated_file_key in variables:
        actual_file_path = variables[updated_file_key]
        # The file already has variables substituted, so we can use it directly
        # But we still need to substitute variables in case there are any remaining
        try:
            with open(actual_file_path, 'r') as f:
                content = f.read()
            from app.services.pipeline_parser import substitute_variables
            substituted_content = substitute_variables(content, variables)
            route_filename = Path(file_path).name.lower()
            if route_filename == "httproute.yaml" and not delete:
                substituted_content, header_cfg, headers_applied = _apply_gateway_response_headers_to_httproute_yaml(
                    substituted_content,
                    component_dir,
                    variables,
                )
            # Write to a new temp file with final substitutions
            fd, final_temp_file = tempfile.mkstemp(suffix='.yaml', prefix='kubectl-apply-final-')
            with os.fdopen(fd, 'w') as f:
                f.write(substituted_content)
            actual_file_path = final_temp_file
            temp_file = final_temp_file
        except Exception as e:
            return False, f"Error processing updated YAML file: {str(e)}"
    else:
        # Use original file from component directory
        if not file_path_obj.exists():
            if delete:
                # For delete operations, file not found is acceptable (--ignore-not-found)
                return True, f"File not found (already deleted): {file_path}"
            return False, f"File not found: {file_path}"
        
        # Read content from file
        try:
            with open(file_path_obj, 'r') as f:
                content = f.read()
        except Exception as e:
            return False, f"Error reading YAML file: {str(e)}"
        
        # Substitute variables in YAML file if variables provided
        if variables:
            try:
                from app.services.pipeline_parser import substitute_variables
                # Substitute variables
                substituted_content = substitute_variables(content, variables)
                # Apply pipeline-driven HTTPRoute header rewrites (generic, app-agnostic)
                route_filename = Path(file_path).name.lower()
                if route_filename == "httproute.yaml" and not delete:
                    substituted_content, header_cfg, headers_applied = _apply_gateway_response_headers_to_httproute_yaml(
                        substituted_content,
                        component_dir,
                        variables,
                    )
                # Write to temp file
                fd, temp_file = tempfile.mkstemp(suffix='.yaml', prefix='kubectl-apply-')
                with os.fdopen(fd, 'w') as f:
                    f.write(substituted_content)
                actual_file_path = temp_file
            except Exception as e:
                if temp_file and os.path.exists(temp_file):
                    os.unlink(temp_file)
                return False, f"Error substituting variables in YAML file: {str(e)}"
    
    # Build kubectl command
    if delete:
        cmd = ["kubectl", "delete", "-f", actual_file_path, "--ignore-not-found"]
    else:
        cmd = ["kubectl", "apply", "-f", actual_file_path]
    
    if namespace:
        cmd.extend(["-n", namespace])
    
    # Set kubeconfig environment
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            env=env
        )
        
        success = result.returncode == 0
        output = result.stdout if success else (result.stderr or result.stdout)
        
        # Clean up temp file
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass
        
        if success:
            if header_cfg and headers_applied:
                ops = {
                    "remove": len(header_cfg.get("remove") or []),
                    "set": len(header_cfg.get("set") or []),
                    "add": len(header_cfg.get("add") or []),
                }
                output = (
                    f"Applied gateway_response_headers to HTTPRoute (remove={ops['remove']}, "
                    f"set={ops['set']}, add={ops['add']}).\n{output}"
                )
            return True, output
        else:
            return False, output
    except subprocess.TimeoutExpired:
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass
        return False, "Command timed out"
    except FileNotFoundError:
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass
        return False, f"Error: {str(e)}"


def _execute_apply_chart(
    task_params: Dict[str, Any],
    cluster_api_url: str,
    cluster_token: str,
    component_dir: Path,
    variables: Dict[str, str],
    log_callback: Optional[Callable[[str], None]] = None
) -> Tuple[bool, str]:
    """Execute helm upgrade --install command"""
    release_name = task_params.get("release_name")
    chart_path = task_params.get("chart")
    namespace = task_params.get("namespace", "default")
    values_file = task_params.get("values_file")
    wait = task_params.get("wait", False)
    # Helm --wait timeout (only used when wait is true). Configurable per pipeline
    # task so slow-first-boot charts (e.g. open-webui downloads an embedding model)
    # don't trip the default 5m deadline. Accepts any helm duration ("5m", "15m", "1h").
    wait_timeout = str(task_params.get("timeout") or "5m").strip()
    _m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", wait_timeout)
    if not _m:
        wait_timeout = "5m"
        _m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", wait_timeout)
    assert _m is not None  # the "5m" fallback always matches the pattern
    _unit_secs = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[_m.group(2)]
    wait_timeout_secs = float(_m.group(1)) * _unit_secs
    # Outer process guard must outlive helm's own --wait deadline so a longer chart
    # timeout isn't cut short by the subprocess kill. Buffer 120s; floor at 600s.
    process_timeout = max(600, int(wait_timeout_secs) + 120) if wait else 600

    if not release_name:
        return False, "release_name not specified for apply_chart task"
    if not chart_path:
        return False, "chart not specified for apply_chart task"
    
    # Validate and resolve chart path
    chart_path_obj = Path(chart_path)
    
    # If relative path, resolve relative to component directory
    if not chart_path_obj.is_absolute():
        chart_path_obj = component_dir / chart_path_obj
    else:
        chart_path_obj = Path(chart_path)
    
    # Resolve to absolute path
    try:
        chart_path_obj = chart_path_obj.resolve()
    except Exception as e:
        return False, f"Error resolving chart path: {str(e)}"
    
    # Verify file exists
    if not chart_path_obj.exists():
        return False, f"Chart file does not exist: {chart_path_obj}"
    
    # Verify it's a file (not directory)
    if not chart_path_obj.is_file():
        return False, f"Chart path is not a file: {chart_path_obj}"
    
    # Verify file is readable
    if not os.access(chart_path_obj, os.R_OK):
        return False, f"Chart file is not readable: {chart_path_obj}"
    
    # Validate and resolve values_file path if provided
    values_file_path = None
    if values_file:
        values_file_obj = Path(values_file)
        
        # If relative path, resolve relative to component directory
        if not values_file_obj.is_absolute():
            values_file_obj = component_dir / values_file_obj
        else:
            values_file_obj = Path(values_file)
        
        # Resolve to absolute path
        try:
            values_file_obj = values_file_obj.resolve()
        except Exception as e:
            return False, f"Error resolving values file path: {str(e)}"
        
        # Verify file exists
        if not values_file_obj.exists():
            return False, f"Values file does not exist: {values_file_obj}"
        
        # Verify it's a file (not directory)
        if not values_file_obj.is_file():
            return False, f"Values file path is not a file: {values_file_obj}"
        
        # Verify file is readable
        if not os.access(values_file_obj, os.R_OK):
            return False, f"Values file is not readable: {values_file_obj}"
        
        # Store absolute path for later use
        values_file_path = str(values_file_obj.absolute())
    
    # Check if file is actually gzipped or just a tar
    # If it's not gzipped, extract it to a temp directory
    chart_path = str(chart_path_obj.absolute())
    temp_chart_dir = None
    cleanup_needed = False
    
    try:
        # Try to open as gzip tar to check if it's actually gzipped
        try:
            with tarfile.open(chart_path_obj, 'r:gz') as tar:
                # File is gzipped, use it directly
                pass
        except (tarfile.ReadError, OSError):
            # File is not gzipped, extract it to temp directory
            temp_chart_dir = tempfile.mkdtemp(prefix='helm-chart-')
            cleanup_needed = True
            
            try:
                with tarfile.open(chart_path_obj, 'r') as tar:
                    safe_extract_tar(tar, temp_chart_dir)
                # Find the chart directory inside (usually the first directory)
                extracted_dirs = [d for d in os.listdir(temp_chart_dir) 
                                 if os.path.isdir(os.path.join(temp_chart_dir, d))]
                if extracted_dirs:
                    chart_path = os.path.join(temp_chart_dir, extracted_dirs[0])
                else:
                    chart_path = temp_chart_dir
            except Exception as e:
                if cleanup_needed and temp_chart_dir and os.path.exists(temp_chart_dir):
                    shutil.rmtree(temp_chart_dir, ignore_errors=True)
                return False, f"Failed to extract chart archive: {str(e)}"
    except Exception as e:
        return False, f"Error checking chart file format: {str(e)}"
    
    # Check release status before installing to handle stuck operations
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    cwd = str(component_dir)
    
    # Check if release exists in the target namespace
    status_cmd = ["helm", "status", release_name, "-n", namespace]
    try:
        status_result = subprocess.run(
            status_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=cwd
        )
        
        # If release exists, check if it's in a pending state
        if status_result.returncode == 0:
            status_output = status_result.stdout.lower()
            # Check for pending states
            if "pending" in status_output or "pending-install" in status_output or "pending-upgrade" in status_output:
                # Wait a bit for the operation to complete (max 60 seconds)
                max_wait = 60
                waited = 0
                while waited < max_wait:
                    time.sleep(2)
                    waited += 2
                    check_result = subprocess.run(
                        status_cmd,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env=env,
                        cwd=cwd
                    )
                    if check_result.returncode == 0:
                        check_output = check_result.stdout.lower()
                        if "pending" not in check_output and "pending-install" not in check_output and "pending-upgrade" not in check_output:
                            break  # Operation completed
                    else:
                        break  # Release might not exist anymore
    except (subprocess.TimeoutExpired, FileNotFoundError):
        # Helm not found or timeout - continue with installation
        pass
    except Exception:
        # Any other error - continue with installation
        pass
    
    # Check for old releases in other namespaces that might conflict
    # List all Helm releases to find any with the same name in different namespaces
    try:
        list_cmd = ["helm", "list", "--all-namespaces", "--output", "json"]
        list_result = subprocess.run(
            list_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=cwd
        )
        
        if list_result.returncode == 0:
            import json
            try:
                releases = json.loads(list_result.stdout)
                for release in releases:
                    if release.get("name") == release_name and release.get("namespace") != namespace:
                        old_namespace = release.get("namespace")
                        # Found an old release in a different namespace - uninstall it
                        uninstall_cmd = ["helm", "uninstall", release_name, "-n", old_namespace]
                        uninstall_result = subprocess.run(
                            uninstall_cmd,
                            capture_output=True,
                            text=True,
                            timeout=60,
                            env=env,
                            cwd=cwd
                        )
                        if uninstall_result.returncode == 0:
                            # Wait a moment for resources to be cleaned up
                            time.sleep(2)
            except (json.JSONDecodeError, KeyError, TypeError):
                # If JSON parsing fails, continue anyway
                pass
    except (subprocess.TimeoutExpired, FileNotFoundError):
        # Helm not found or timeout - continue with installation
        pass
    except Exception:
        # Any other error - continue with installation
        pass
    
    # Clean up any orphaned ClusterRoleBindings from previous installations
    # Helm chart might try to create "headlamp-admin" but we create "headlamp-admin-binding" manually
    # If an old "headlamp-admin" exists, delete it to avoid conflicts
    try:
        delete_crb_cmd = ["kubectl", "delete", "clusterrolebinding", "headlamp-admin", "--ignore-not-found"]
        subprocess.run(
            delete_crb_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=cwd
        )
    except Exception:
        # Best effort - continue if deletion fails
        pass
    
    # Check for Helm conflicts before starting
    output_lines = [f"Checking for existing Helm operations for {release_name}..."]
    status_cmd = ["helm", "status", release_name, "-n", namespace]
    
    try:
        status_result = subprocess.run(
            status_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=cwd
        )
        
        if status_result.returncode == 0:
            status_output = status_result.stdout.lower()
            # Check for pending states
            if "pending" in status_output or "pending-install" in status_output or "pending-upgrade" in status_output:
                output_lines.append(f"⚠️  Detected pending Helm operation for {release_name}")
                output_lines.append("Attempting to resolve conflict...")
                
                # Try to rollback first
                rollback_cmd = ["helm", "rollback", release_name, "-n", namespace]
                rollback_result = subprocess.run(
                    rollback_cmd,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    env=env,
                    cwd=cwd
                )
                
                if rollback_result.returncode == 0:
                    output_lines.append("✓ Resolved via rollback, waiting 5 seconds...")
                    time.sleep(5)
                else:
                    # If rollback fails, try to uninstall
                    output_lines.append("Rollback failed, attempting uninstall...")
                    uninstall_cmd = ["helm", "uninstall", release_name, "-n", namespace, "--ignore-not-found"]
                    uninstall_result = subprocess.run(
                        uninstall_cmd,
                        capture_output=True,
                        text=True,
                        timeout=60,
                        env=env,
                        cwd=cwd
                    )
                    
                    if uninstall_result.returncode == 0:
                        output_lines.append("✓ Resolved via uninstall, waiting 3 seconds...")
                        time.sleep(3)
                    else:
                        output_lines.append(f"⚠️  Could not automatically resolve: {uninstall_result.stderr}")
                        # Continue anyway - --force flag might help
    except (subprocess.TimeoutExpired, FileNotFoundError):
        # Helm not found or timeout - continue with installation
        pass
    except Exception:
        # Any other error - continue with installation
        pass
    
    # Build helm command. NOTE: no --force. --force uses a delete+replace
    # strategy that fails on immutable bound resources (e.g. a PVC retained via
    # helm.sh/resource-policy: keep across an uninstall -> reinstall): helm tries
    # to null out the bound PVC's volumeName/storageClassName -> "spec is immutable
    # after creation" and the whole install aborts before HTTPRoutes are applied.
    # Stuck/pending operations are already resolved by the rollback/uninstall
    # recovery above, so --force is redundant here. Without it, helm adopts the
    # surviving PVC via a normal 3-way merge (ownership metadata still matches).
    cmd = [
        "helm", "upgrade", "--install",
        release_name,
        chart_path,
        "-n", namespace,
        "--create-namespace"
    ]
    
    if wait:
        cmd.append("--wait")
        cmd.append("--timeout")  # Add timeout for wait
        cmd.append(wait_timeout)  # configurable via task's `timeout:` (default 5m)
    
    tmp_values_path = None
    if values_file_path:
        from app.services.pipeline_parser import substitute_variables
        with open(values_file_path, 'r') as _vf:
            _values_content = _vf.read()
        _substituted = substitute_variables(_values_content, variables)
        if _substituted != _values_content:
            _tmp_vf = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
            _tmp_vf.write(_substituted)
            _tmp_vf.close()
            tmp_values_path = _tmp_vf.name
            values_file_path = tmp_values_path
        cmd.extend(["-f", values_file_path])
    
    # Add debug output
    output_lines.append(f"Executing: {' '.join(cmd)}")
    if log_callback:
        log_callback(f"Executing: {' '.join(cmd)}\n")
        if wait:
            log_callback("Waiting for Helm release to be ready (this may take several minutes)...\n")
    
    try:
        # Use Popen for real-time output streaming
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=cwd,
            bufsize=1,  # Line buffered
            universal_newlines=True
        )
        
        stdout_lines: List[str] = []
        stderr_lines: List[str] = []
        
        # Stream output in real-time
        def read_output(pipe, lines_list, is_stderr=False):
            """Read from pipe and stream to callback"""
            try:
                for line in iter(pipe.readline, ''):
                    if line:
                        lines_list.append(line.rstrip())
                        # Stream to callback if available
                        if log_callback:
                            prefix = "Helm stderr: " if is_stderr else "Helm output: "
                            log_callback(f"{prefix}{line}")
            except Exception:
                pass
            finally:
                pipe.close()
        
        # Start threads to read stdout and stderr
        stdout_thread = threading.Thread(target=read_output, args=(process.stdout, stdout_lines, False))
        stderr_thread = threading.Thread(target=read_output, args=(process.stderr, stderr_lines, True))
        stdout_thread.daemon = True
        stderr_thread.daemon = True
        stdout_thread.start()
        stderr_thread.start()
        
        # If wait is enabled, add periodic status updates
        status_update_thread = None
        if wait and log_callback:
            def periodic_status_updates():
                """Periodically check Helm release status and show what's waiting"""
                start_time = time.time()
                last_update = 0
                update_interval = 15  # Update every 15 seconds
                
                while process.poll() is None:  # While process is still running
                    elapsed = time.time() - start_time
                    if elapsed - last_update >= update_interval:
                        last_update = elapsed
                        try:
                            # Check Helm release status
                            status_cmd = ["helm", "status", release_name, "-n", namespace]
                            status_result = subprocess.run(
                                status_cmd,
                                capture_output=True,
                                text=True,
                                timeout=10,
                                env=env,
                                cwd=cwd
                            )
                            
                            if status_result.returncode == 0:
                                status_output = status_result.stdout
                                release_pending = "pending" in status_output.lower() or "pending-install" in status_output.lower() or "pending-upgrade" in status_output.lower()
                                
                                # Always check for pending resources, even if release is pending
                                # Check for resources using kubectl
                                try:
                                    # Get all resources in the namespace with the release label
                                    kubectl_cmd = ["kubectl", "get", "all", "-n", namespace, 
                                                  "-l", f"app.kubernetes.io/instance={release_name}",
                                                  "-o", "wide", "--no-headers"]
                                    kubectl_result = subprocess.run(
                                        kubectl_cmd,
                                        capture_output=True,
                                        text=True,
                                        timeout=10,
                                        env=env,
                                        cwd=cwd
                                    )
                                    
                                    pending_resources = []
                                    if kubectl_result.returncode == 0 and kubectl_result.stdout:
                                        # Parse resources and find pending/failed ones
                                        for line in kubectl_result.stdout.split('\n'):
                                            if line.strip():
                                                parts = line.split()
                                                if len(parts) >= 2:
                                                    resource_type_name = parts[0]
                                                    status = parts[1] if len(parts) > 1 else ""
                                                    # Check for pending, failed, or not ready resources
                                                    if ("Pending" in status or "ContainerCreating" in status or 
                                                        "Init:" in status or "Failed" in status or 
                                                        "Error" in status or "CrashLoopBackOff" in status or
                                                        "/0" in status):  # e.g., "0/1" means not ready
                                                        pending_resources.append((resource_type_name, status))
                                    
                                    # Also check ReplicaSets and Deployments separately for failures
                                    if not pending_resources or len(pending_resources) < 3:
                                        try:
                                            # Check ReplicaSets for failures
                                            rs_cmd = ["kubectl", "get", "replicasets", "-n", namespace,
                                                     "-l", f"app.kubernetes.io/instance={release_name}",
                                                     "-o", "wide", "--no-headers"]
                                            rs_result = subprocess.run(
                                                rs_cmd,
                                                capture_output=True,
                                                text=True,
                                                timeout=10,
                                                env=env,
                                                cwd=cwd
                                            )
                                            if rs_result.returncode == 0 and rs_result.stdout:
                                                for line in rs_result.stdout.split('\n'):
                                                    if line.strip():
                                                        parts = line.split()
                                                        if len(parts) >= 3:
                                                            rs_name = parts[0]
                                                            desired = parts[1] if len(parts) > 1 else ""
                                                            current = parts[2] if len(parts) > 2 else ""
                                                            ready = parts[3] if len(parts) > 3 else ""
                                                            # If desired > ready, it's not ready
                                                            if desired and ready and desired != ready:
                                                                if f"replicaset/{rs_name}" not in [r[0] for r in pending_resources]:
                                                                    pending_resources.append((f"replicaset/{rs_name}", f"{ready}/{desired} ready"))
                                        except Exception:
                                            pass
                                    
                                    # Check Deployments for failures
                                    if not pending_resources or len(pending_resources) < 3:
                                        try:
                                            deploy_cmd = ["kubectl", "get", "deployments", "-n", namespace,
                                                         "-l", f"app.kubernetes.io/instance={release_name}",
                                                         "-o", "wide", "--no-headers"]
                                            deploy_result = subprocess.run(
                                                deploy_cmd,
                                                capture_output=True,
                                                text=True,
                                                timeout=10,
                                                env=env,
                                                cwd=cwd
                                            )
                                            if deploy_result.returncode == 0 and deploy_result.stdout:
                                                for line in deploy_result.stdout.split('\n'):
                                                    if line.strip():
                                                        parts = line.split()
                                                        if len(parts) >= 3:
                                                            deploy_name = parts[0]
                                                            desired = parts[1] if len(parts) > 1 else ""
                                                            current = parts[2] if len(parts) > 2 else ""
                                                            ready = parts[3] if len(parts) > 3 else ""
                                                            # If desired > ready, it's not ready
                                                            if desired and ready and desired != ready:
                                                                if f"deployment/{deploy_name}" not in [r[0] for r in pending_resources]:
                                                                    pending_resources.append((f"deployment/{deploy_name}", f"{ready}/{desired} ready"))
                                        except Exception:
                                            pass
                                            
                                    if pending_resources:
                                        log_callback(f"\n⏳ Waiting for resources... ({int(elapsed)}s elapsed)\n")
                                        # Check reasons for pending resources
                                        for resource_type_name, resource_status in pending_resources[:3]:
                                            resource_parts = resource_type_name.split('/')
                                            if len(resource_parts) == 2:
                                                resource_type = resource_parts[0]
                                                resource_name = resource_parts[1]
                                                
                                                # Get detailed reason using kubectl describe
                                                try:
                                                    describe_cmd = ["kubectl", "describe", resource_type, resource_name, "-n", namespace]
                                                    describe_result = subprocess.run(
                                                        describe_cmd,
                                                        capture_output=True,
                                                        text=True,
                                                        timeout=10,
                                                        env=env,
                                                        cwd=cwd
                                                    )
                                                    
                                                    if describe_result.returncode == 0:
                                                        describe_output = describe_result.stdout
                                                        reason_lines = []
                                                        
                                                        # For pods, check conditions and events
                                                        if resource_type.lower() == 'pod':
                                                            in_conditions = False
                                                            current_condition = None
                                                            for line in describe_output.split('\n'):
                                                                # Check Conditions section
                                                                if 'Conditions:' in line:
                                                                    in_conditions = True
                                                                    continue
                                                                if in_conditions:
                                                                    if line.strip().startswith('Type'):
                                                                        continue
                                                                    if 'Type:' in line:
                                                                        current_condition = line.split('Type:')[-1].strip().split()[0]
                                                                    elif 'Reason:' in line and current_condition:
                                                                        reason = line.split('Reason:')[-1].strip()
                                                                        # Only show non-normal reasons
                                                                        if reason and reason not in ['PodScheduled', 'Initialized', 'Ready', 'ContainersReady']:
                                                                            reason_lines.append(f"{current_condition}: {reason}")
                                                                    elif 'Message:' in line and current_condition:
                                                                        message = line.split('Message:')[-1].strip()
                                                                        if message and len(message) < 120:
                                                                            reason_lines.append(f"  {message}")
                                                                        if line.strip() == '':
                                                                            in_conditions = False
                                                                            current_condition = None
                                                            
                                                            # Check Events section for warnings/errors
                                                            in_events = False
                                                            for line in describe_output.split('\n'):
                                                                if 'Events:' in line:
                                                                    in_events = True
                                                                    continue
                                                                if in_events and line.strip():
                                                                    # Look for recent warning/error events
                                                                    if any(keyword in line for keyword in ['Warning', 'Error', 'Failed', 'BackOff']):
                                                                        # Extract the message part
                                                                        parts = line.split()
                                                                        if len(parts) >= 3:
                                                                            event_type = parts[1] if len(parts) > 1 else ""
                                                                            if event_type in ['Warning', 'Error']:
                                                                                # Get the message (usually after the event type)
                                                                                msg_parts = parts[2:] if len(parts) > 2 else []
                                                                                if msg_parts:
                                                                                    event_msg = ' '.join(msg_parts[:5])  # First 5 words
                                                                                    if event_msg not in reason_lines:
                                                                                        reason_lines.append(f"Event: {event_msg}")
                                                            
                                                            # If no specific reasons found, check for common issues
                                                            if not reason_lines:
                                                                if 'Unschedulable' in describe_output:
                                                                    reason_lines.append("Pod is unschedulable")
                                                                if 'ImagePullBackOff' in describe_output or 'ErrImagePull' in describe_output:
                                                                    reason_lines.append("Image pull failed")
                                                                if 'Insufficient' in describe_output:
                                                                    reason_lines.append("Insufficient resources")
                                                        
                                                        # For ReplicaSets, check conditions and events
                                                        elif resource_type.lower() == 'replicaset' or resource_type.lower() == 'rs':
                                                            # Check Conditions section
                                                            in_conditions = False
                                                            for line in describe_output.split('\n'):
                                                                if 'Conditions:' in line:
                                                                    in_conditions = True
                                                                    continue
                                                                if in_conditions:
                                                                    if 'Type:' in line:
                                                                        condition_type = line.split('Type:')[-1].strip()
                                                                        if condition_type == 'ReplicaFailure':
                                                                            reason_lines.append(f"Condition: {condition_type}")
                                                                    elif 'Reason:' in line and in_conditions:
                                                                        reason = line.split('Reason:')[-1].strip()
                                                                        if reason and reason not in ['NewReplicaSetAvailable']:
                                                                            reason_lines.append(f"Reason: {reason}")
                                                                    elif 'Message:' in line and in_conditions:
                                                                        message = line.split('Message:')[-1].strip()
                                                                        if message and len(message) < 200:
                                                                            reason_lines.append(f"  {message}")
                                                                    if line.strip() == '':
                                                                        in_conditions = False
                                                            
                                                            # Check Events section for errors
                                                            in_events = False
                                                            for line in describe_output.split('\n'):
                                                                if 'Events:' in line:
                                                                    in_events = True
                                                                    continue
                                                                if in_events and line.strip():
                                                                    if any(keyword in line for keyword in ['Warning', 'Error', 'Failed', 'FailedCreate']):
                                                                        # Extract the message part
                                                                        parts = line.split()
                                                                        if len(parts) >= 3:
                                                                            event_type = parts[1] if len(parts) > 1 else ""
                                                                            if event_type in ['Warning', 'Error']:
                                                                                # Get the message (usually after the event type)
                                                                                msg_parts = parts[2:] if len(parts) > 2 else []
                                                                                if msg_parts:
                                                                                    # Take first meaningful part of error message
                                                                                    event_msg = ' '.join(msg_parts[:8])
                                                                                    if 'forbidden' in event_msg.lower() or 'error' in event_msg.lower() or 'failed' in event_msg.lower():
                                                                                        reason_lines.append(f"Event: {event_msg}")
                                                        
                                                        # For Deployments, check conditions
                                                        elif resource_type.lower() == 'deployment' or resource_type.lower() == 'deploy':
                                                            in_conditions = False
                                                            for line in describe_output.split('\n'):
                                                                if 'Conditions:' in line:
                                                                    in_conditions = True
                                                                    continue
                                                                if in_conditions:
                                                                    if 'Type:' in line:
                                                                        condition_type = line.split('Type:')[-1].strip()
                                                                        if condition_type in ['Progressing', 'Available']:
                                                                            # Check if it's False
                                                                            continue
                                                                    elif 'Status:' in line and in_conditions:
                                                                        status = line.split('Status:')[-1].strip()
                                                                        if status == 'False':
                                                                            reason_lines.append(f"Status: {status}")
                                                                    elif 'Reason:' in line and in_conditions:
                                                                        reason = line.split('Reason:')[-1].strip()
                                                                        if reason and reason not in ['NewReplicaSetAvailable', 'MinimumReplicasAvailable']:
                                                                            reason_lines.append(f"Reason: {reason}")
                                                                    elif 'Message:' in line and in_conditions:
                                                                        message = line.split('Message:')[-1].strip()
                                                                        if message and len(message) < 200:
                                                                            reason_lines.append(f"  {message}")
                                                                    if line.strip() == '':
                                                                        in_conditions = False
                                                        
                                                        # For other resource types, check status/conditions
                                                        else:
                                                            for line in describe_output.split('\n'):
                                                                if 'Status:' in line and ('Pending' in line or 'Failed' in line):
                                                                    status_info = line.split('Status:')[-1].strip()
                                                                    if status_info and len(status_info) < 100:
                                                                        reason_lines.append(status_info)
                                                                if 'Reason:' in line:
                                                                    reason = line.split('Reason:')[-1].strip()
                                                                    if reason and reason not in ['Progressing', 'Available']:
                                                                        reason_lines.append(f"Reason: {reason}")
                                                        
                                                        if reason_lines:
                                                            log_callback(f"   - {resource_name} ({resource_status}):\n")
                                                            for reason_line in reason_lines[:2]:  # Show first 2 reasons
                                                                log_callback(f"     → {reason_line}\n")
                                                        else:
                                                            log_callback(f"   - {resource_name}: {resource_status}\n")
                                                    else:
                                                        log_callback(f"   - {resource_name}: {resource_status}\n")
                                                except Exception:
                                                    # If describe fails, just show status
                                                    log_callback(f"   - {resource_name}: {resource_status}\n")
                                        
                                        if len(pending_resources) > 3:
                                            log_callback(f"   ... and {len(pending_resources) - 3} more resources pending\n")
                                    elif kubectl_result.returncode == 0:
                                        # No pending resources found, but check if release is pending
                                        if release_pending:
                                            if "pending-install" in status_output.lower():
                                                log_callback(f"\n⏳ Release is pending installation... ({int(elapsed)}s elapsed)\n")
                                            elif "pending-upgrade" in status_output.lower():
                                                log_callback(f"\n⏳ Release is pending upgrade... ({int(elapsed)}s elapsed)\n")
                                        else:
                                            log_callback(f"\n⏳ Waiting for resources to be ready... ({int(elapsed)}s elapsed)\n")
                                    else:
                                        log_callback(f"\n⏳ Waiting for resources to be ready... ({int(elapsed)}s elapsed)\n")
                                except Exception:
                                    log_callback(f"\n⏳ Waiting for resources to be ready... ({int(elapsed)}s elapsed)\n")
                                
                                # If no pending resources found but release is pending, show that
                                if release_pending and not pending_resources:
                                    if "pending-install" in status_output.lower():
                                        log_callback(f"\n⏳ Release is pending installation... ({int(elapsed)}s elapsed)\n")
                                    elif "pending-upgrade" in status_output.lower():
                                        log_callback(f"\n⏳ Release is pending upgrade... ({int(elapsed)}s elapsed)\n")
                            else:
                                # Release might not exist yet, check for pods anyway
                                try:
                                    # Get all pods in the namespace with the release label
                                    kubectl_cmd = ["kubectl", "get", "pods", "-n", namespace, 
                                                  "-l", f"app.kubernetes.io/instance={release_name}",
                                                  "-o", "wide", "--no-headers"]
                                    kubectl_result = subprocess.run(
                                        kubectl_cmd,
                                        capture_output=True,
                                        text=True,
                                        timeout=10,
                                        env=env,
                                        cwd=cwd
                                    )
                                    
                                    if kubectl_result.returncode == 0 and kubectl_result.stdout:
                                        # Parse pods and find pending ones
                                        pending_resources = []
                                        for line in kubectl_result.stdout.split('\n'):
                                            if line.strip():
                                                parts = line.split()
                                                if len(parts) >= 2:
                                                    resource_type_name = f"pod/{parts[0]}"
                                                    status = parts[1] if len(parts) > 1 else ""
                                                    if "Pending" in status or "ContainerCreating" in status or "Init:" in status:
                                                        pending_resources.append((resource_type_name, status))
                                        
                                        if pending_resources:
                                            log_callback(f"\n⏳ Waiting for resources... ({int(elapsed)}s elapsed)\n")
                                            # Check reasons for pending resources (same logic as above)
                                            for resource_type_name, resource_status in pending_resources[:3]:
                                                resource_parts = resource_type_name.split('/')
                                                if len(resource_parts) == 2:
                                                    resource_type = resource_parts[0]
                                                    resource_name = resource_parts[1]
                                                    
                                                    # Get detailed reason using kubectl describe
                                                    try:
                                                        describe_cmd = ["kubectl", "describe", resource_type, resource_name, "-n", namespace]
                                                        describe_result = subprocess.run(
                                                            describe_cmd,
                                                            capture_output=True,
                                                            text=True,
                                                            timeout=10,
                                                            env=env,
                                                            cwd=cwd
                                                        )
                                                        
                                                        if describe_result.returncode == 0:
                                                            describe_output = describe_result.stdout
                                                            reason_lines = []
                                                            
                                                            # For pods, check conditions and events
                                                            if resource_type.lower() == 'pod':
                                                                in_conditions = False
                                                                current_condition = None
                                                                for line in describe_output.split('\n'):
                                                                    # Check Conditions section
                                                                    if 'Conditions:' in line:
                                                                        in_conditions = True
                                                                        continue
                                                                    if in_conditions:
                                                                        if line.strip().startswith('Type'):
                                                                            continue
                                                                        if 'Type:' in line:
                                                                            current_condition = line.split('Type:')[-1].strip().split()[0]
                                                                        elif 'Reason:' in line and current_condition:
                                                                            reason = line.split('Reason:')[-1].strip()
                                                                            # Only show non-normal reasons
                                                                            if reason and reason not in ['PodScheduled', 'Initialized', 'Ready', 'ContainersReady']:
                                                                                reason_lines.append(f"{current_condition}: {reason}")
                                                                        elif 'Message:' in line and current_condition:
                                                                            message = line.split('Message:')[-1].strip()
                                                                            if message and len(message) < 120:
                                                                                reason_lines.append(f"  {message}")
                                                                            if line.strip() == '':
                                                                                in_conditions = False
                                                                                current_condition = None
                                                                
                                                                # Check Events section for warnings/errors
                                                                in_events = False
                                                                for line in describe_output.split('\n'):
                                                                    if 'Events:' in line:
                                                                        in_events = True
                                                                        continue
                                                                    if in_events and line.strip():
                                                                        # Look for recent warning/error events
                                                                        if any(keyword in line for keyword in ['Warning', 'Error', 'Failed', 'BackOff']):
                                                                            # Extract the message part
                                                                            parts = line.split()
                                                                            if len(parts) >= 3:
                                                                                event_type = parts[1] if len(parts) > 1 else ""
                                                                                if event_type in ['Warning', 'Error']:
                                                                                    # Get the message (usually after the event type)
                                                                                    msg_parts = parts[2:] if len(parts) > 2 else []
                                                                                    if msg_parts:
                                                                                        event_msg = ' '.join(msg_parts[:5])  # First 5 words
                                                                                        if event_msg not in reason_lines:
                                                                                            reason_lines.append(f"Event: {event_msg}")
                                                                
                                                                # If no specific reasons found, check for common issues
                                                                if not reason_lines:
                                                                    if 'Unschedulable' in describe_output:
                                                                        reason_lines.append("Pod is unschedulable")
                                                                    if 'ImagePullBackOff' in describe_output or 'ErrImagePull' in describe_output:
                                                                        reason_lines.append("Image pull failed")
                                                                    if 'Insufficient' in describe_output:
                                                                        reason_lines.append("Insufficient resources")
                                                            
                                                            if reason_lines:
                                                                log_callback(f"   - {resource_name} ({resource_status}):\n")
                                                                for reason_line in reason_lines[:2]:  # Show first 2 reasons
                                                                    log_callback(f"     → {reason_line}\n")
                                                            else:
                                                                log_callback(f"   - {resource_name}: {resource_status}\n")
                                                        else:
                                                            log_callback(f"   - {resource_name}: {resource_status}\n")
                                                    except Exception:
                                                        # If describe fails, just show status
                                                        log_callback(f"   - {resource_name}: {resource_status}\n")
                                            
                                            if len(pending_resources) > 3:
                                                log_callback(f"   ... and {len(pending_resources) - 3} more resources pending\n")
                                        else:
                                            log_callback(f"\n⏳ Installing release... ({int(elapsed)}s elapsed)\n")
                                    else:
                                        log_callback(f"\n⏳ Installing release... ({int(elapsed)}s elapsed)\n")
                                except Exception:
                                    log_callback(f"\n⏳ Installing release... ({int(elapsed)}s elapsed)\n")
                        except Exception:
                            # If status check fails, just show elapsed time
                            elapsed = time.time() - start_time
                            log_callback(f"\n⏳ Installation in progress... ({int(elapsed)}s elapsed)\n")
                        
                        # Don't update too frequently
                        time.sleep(update_interval)
            
            status_update_thread = threading.Thread(target=periodic_status_updates)
            status_update_thread.daemon = True
            status_update_thread.start()
        
        # Wait for process to complete with timeout
        try:
            returncode = process.wait(timeout=process_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            returncode = -1
            if log_callback:
                log_callback(f"\n❌ Helm command timed out after {process_timeout} seconds\n")
            return False, "\n".join(output_lines) + f"\n\nHelm command timed out after {process_timeout} seconds"
        
        # Wait for threads to finish reading
        stdout_thread.join(timeout=5)
        stderr_thread.join(timeout=5)
        if status_update_thread:
            status_update_thread.join(timeout=2)
        
        # Add command output to logs
        if stdout_lines:
            output_lines.append(f"Helm output:\n" + "\n".join(stdout_lines))
        if stderr_lines:
            output_lines.append(f"Helm stderr:\n" + "\n".join(stderr_lines))
        
        success = returncode == 0
        output = "\n".join(output_lines)
        if not success:
            output += f"\n\nExit code: {returncode}"
        
        # Clean up temp directory if we created one
        if cleanup_needed and temp_chart_dir and os.path.exists(temp_chart_dir):
            try:
                shutil.rmtree(temp_chart_dir, ignore_errors=True)
            except Exception:
                pass  # Best effort cleanup
        if tmp_values_path and os.path.exists(tmp_values_path):
            try:
                os.unlink(tmp_values_path)
            except Exception:
                pass
        
        if success:
            return True, output
        else:
            # Provide better error message for concurrent operations
            if "another operation" in output.lower():
                # Try one more time to resolve
                output_lines.append("\n⚠️  Helm conflict detected, attempting final resolution...")
                uninstall_cmd = ["helm", "uninstall", release_name, "-n", namespace, "--ignore-not-found"]
                uninstall_result = subprocess.run(
                    uninstall_cmd,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    env=env,
                    cwd=cwd
                )
                
                if uninstall_result.returncode == 0:
                    output_lines.append("✓ Stuck release removed, you can retry the installation")
                    output = "\n".join(output_lines)
                    return False, output
                
                error_msg = f"Helm operation conflict detected.\n\n{output}\n\n"
                error_msg += "This usually means a previous installation is still in progress or stuck.\n"
                error_msg += "You can:\n"
                error_msg += f"1. Wait a few minutes and try again\n"
                error_msg += f"2. Manually check the release status: helm status {release_name} -n {namespace}\n"
                error_msg += f"3. If stuck, you may need to manually rollback or delete the release: helm uninstall {release_name} -n {namespace}"
                return False, error_msg
            return False, output
    except subprocess.TimeoutExpired:
        return False, "Helm command timed out"
    except FileNotFoundError:
        return False, "helm command not found. Please install Helm."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_rollout(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Execute kubectl rollout status command"""
    deployment = task_params.get("deployment")
    statefulset = task_params.get("statefulset")
    daemonset = task_params.get("daemonset")
    namespace = task_params.get("namespace", "default")
    timeout = task_params.get("timeout", "120s")
    
    resource_type = None
    resource_name = None
    
    if deployment:
        resource_type = "deployment"
        resource_name = deployment
    elif statefulset:
        resource_type = "statefulset"
        resource_name = statefulset
    elif daemonset:
        resource_type = "daemonset"
        resource_name = daemonset
    else:
        return False, "No resource specified for rollout task (deployment, statefulset, or daemonset)"
    
    # Set kubeconfig environment
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    # First, check if the resource exists
    check_cmd = [
        "kubectl", "get", resource_type, resource_name,
        "-n", namespace,
        "--ignore-not-found"
    ]
    
    try:
        check_result = subprocess.run(
            check_cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env
        )
        
        if check_result.returncode != 0 or not check_result.stdout.strip():
            # Resource doesn't exist - try to find similar resources
            list_cmd = [
                "kubectl", "get", resource_type,
                "-n", namespace,
                "-o", "name"
            ]
            list_result = subprocess.run(
                list_cmd,
                capture_output=True,
                text=True,
                timeout=30,
                env=env
            )
            
            available_resources = []
            if list_result.returncode == 0:
                available_resources = [line.strip().replace(f"{resource_type}/", "") for line in list_result.stdout.strip().split('\n') if line.strip()]
            
            error_msg = f"Resource {resource_type}/{resource_name} not found in namespace {namespace}"
            if available_resources:
                error_msg += f". Available {resource_type}s: {', '.join(available_resources[:5])}"
            return False, error_msg
    except Exception as e:
        # If check fails, continue anyway - the rollout command will fail with a better error
        pass
    
    # Build kubectl rollout status command
    cmd = [
        "kubectl", "rollout", "status",
        f"{resource_type}/{resource_name}",
        "-n", namespace,
        "--timeout", timeout
    ]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            env=env
        )
        
        if result.returncode == 0:
            return True, result.stdout
        else:
            return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, f"Rollout timed out after {timeout}"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_exec_command(
    task: Dict[str, Any],
    cluster_api_url: str,
    cluster_token: str,
    component_dir: Path,
    variables: Dict[str, str],
    log_callback: Optional[Callable[[str], None]] = None
) -> Tuple[bool, str]:
    """
    Execute a generic kubectl command block (shell via /bin/sh -c).
    Designed for automation steps that are not covered by built-in tasks.

    Supports:
      - wait_for_pod_ready (label selector)
      - run a list of kubectl commands
      - or run a single multiline shell script

    Common use: init Garage layout after backend install and before UI install.

    IMPORTANT: unlike other task types, $VAR/${VAR} references in 'script'/'commands'
    are intentionally left un-substituted here and are instead exported as real
    subprocess environment variables. Bash expands "$VAR" as a single opaque value
    at runtime (no re-parsing of quotes/backticks/command-substitution inside it),
    which is safe even when a variable's value is attacker-influenced (e.g. came
    from a component install request). Pre-substituting variable values into the
    script text via Python string replacement, as other task types do, would let
    a value containing '"', backticks or '$( )' break out of the script's
    intended shell quoting and inject arbitrary commands.
    """
    from app.services.pipeline_parser import substitute_variables
    namespace = substitute_variables(str(task.get("namespace", "default")), variables)

    # Either provide:
    # - script: multiline shell
    # or:
    # - commands: list[str]
    script = task.get("script")
    commands = task.get("commands")

    if not script and not commands:
        return False, "exec_command requires either 'script' or 'commands'"

    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in variables.items()})
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)

    # Prepare shell execution
    # We run through: sh -c "<script>" to allow pipes, vars, command substitution.
    def _run_shell(sh_script: str, timeout: int = 600) -> Tuple[bool, str]:
        cmd = ["bash", "-lc", sh_script]  # bash -lc gives a predictable shell + supports pipefail
        if log_callback:
            log_callback(f"Executing exec_command script in namespace '{namespace}'...\n")
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                cwd=str(component_dir)
            )
            out = (result.stdout or "").strip()
            err = (result.stderr or "").strip()
            if result.returncode == 0:
                return True, out if out else "OK"
            return False, err if err else out if out else f"Command failed with exit code {result.returncode}"
        except subprocess.TimeoutExpired:
            return False, f"exec_command timed out after {timeout}s"
        except FileNotFoundError as e:
            return False, f"Shell not found: {str(e)}"
        except Exception as e:
            return False, f"Error executing exec_command: {str(e)}"

    # If commands list provided, join with '&&' so it fails fast.
    if commands and isinstance(commands, list):
        joined = "set -euo pipefail\n" + "\n".join(commands)
        return _run_shell(joined)

    # Otherwise run provided script
    if script and isinstance(script, str):
        final_script = "set -euo pipefail\n" + script
        return _run_shell(final_script)

    return False, "Invalid exec_command payload (script must be string, commands must be list)"





def _execute_delete_secret(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Delete a Kubernetes Secret"""
    secret_name = task_params.get("secret_name")
    namespace = task_params.get("namespace", "default")
    
    if not secret_name:
        return False, "secret_name not specified for delete_secret task"
    
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    # Delete secret using kubectl
    cmd = ["kubectl", "delete", "secret", secret_name, "-n", namespace, "--ignore-not-found"]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            env=env
        )
        
        # kubectl delete returns 0 even if resource doesn't exist with --ignore-not-found
        if result.returncode == 0:
            if "not found" in result.stdout.lower() or "not found" in result.stderr.lower():
                return True, f"Secret '{secret_name}' not found (already deleted)"
            return True, f"Secret '{secret_name}' deleted successfully"
        else:
            return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_delete_release(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Execute helm uninstall command, and if release doesn't exist, search across all namespaces and clean up resources by label"""
    release_name = task_params.get("release_name")
    namespace = task_params.get("namespace", "default")
    
    if not release_name:
        return False, "release_name not specified for delete_release task"
    
    # Set kubeconfig environment
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    cwd = os.getcwd()
    
    output_lines = []
    release_not_found = False
    actual_namespace = namespace
    
    # First, try to uninstall in the specified namespace
    cmd = [
        "helm", "uninstall",
        release_name,
        "-n", namespace
    ]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            env=env,
            cwd=cwd
        )
        
        # Helm uninstall returns 0 even if release doesn't exist
        if result.returncode == 0:
            output_lines.append(result.stdout or f"Release {release_name} uninstalled from namespace {namespace}")
            return True, "\n".join(output_lines)
        else:
            # Check if the error is "release not found"
            error_output = (result.stderr or result.stdout).lower()
            if "not found" in error_output or "release: not found" in error_output:
                release_not_found = True
                output_lines.append(f"Release {release_name} not found in namespace '{namespace}'")
            else:
                return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Helm command timed out"
    except FileNotFoundError:
        return False, "helm command not found. Please install Helm."
    except Exception as e:
        return False, f"Error: {str(e)}"
    
    # If release not found in specified namespace, search across all namespaces
    if release_not_found:
        output_lines.append(f"\n⚠️  Searching for release '{release_name}' across all namespaces...")
        try:
            # List all Helm releases
            list_cmd = ["helm", "list", "--all-namespaces", "--output", "json"]
            list_result = subprocess.run(
                list_cmd,
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
                cwd=cwd
            )
            
            if list_result.returncode == 0:
                import json
                try:
                    releases = json.loads(list_result.stdout)
                    for release in releases:
                        if release.get("name") == release_name:
                            actual_namespace = release.get("namespace")
                            output_lines.append(f"✓ Found release '{release_name}' in namespace '{actual_namespace}'")
                            
                            # Uninstall from the correct namespace
                            uninstall_cmd = ["helm", "uninstall", release_name, "-n", actual_namespace]
                            uninstall_result = subprocess.run(
                                uninstall_cmd,
                                capture_output=True,
                                text=True,
                                timeout=300,
                                env=env,
                                cwd=cwd
                            )
                            
                            if uninstall_result.returncode == 0:
                                output_lines.append(f"✓ Release '{release_name}' uninstalled from namespace '{actual_namespace}'")
                                return True, "\n".join(output_lines)
                            else:
                                output_lines.append(f"⚠️  Failed to uninstall from namespace '{actual_namespace}': {uninstall_result.stderr or uninstall_result.stdout}")
                except (json.JSONDecodeError, KeyError, TypeError):
                    output_lines.append("⚠️  Could not parse Helm release list")
        except Exception as e:
            output_lines.append(f"⚠️  Error searching for release: {str(e)}")
    
    # If release doesn't exist, try to clean up resources that might have been created
    # by the Helm chart (resources are typically labeled with app.kubernetes.io/instance=release_name)
    if release_not_found:
        output_lines.append(f"\n⚠️  Helm release not found, attempting to clean up resources by label...")
        
        # Try to delete resources with the release label in the actual namespace (or original namespace if not found)
        cleanup_namespace = actual_namespace if 'actual_namespace' in locals() else namespace
        label_selector = f"app.kubernetes.io/instance={release_name}"
        resource_types = [
            "deployments", "replicasets", "statefulsets", "daemonsets",
            "services", "configmaps", "secrets", "serviceaccounts",
            "roles", "rolebindings", "clusterroles", "clusterrolebindings"
        ]
        
        deleted_resources = []
        for resource_type in resource_types:
            try:
                # Try to get resources with the label
                get_cmd = ["kubectl", "get", resource_type, "-n", cleanup_namespace, 
                          "-l", label_selector, "-o", "name", "--no-headers"]
                get_result = subprocess.run(
                    get_cmd,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=env,
                    cwd=cwd
                )
                
                if get_result.returncode == 0 and get_result.stdout.strip():
                    # Found resources, delete them
                    resources = [r.strip() for r in get_result.stdout.strip().split('\n') if r.strip()]
                    for resource in resources:
                        try:
                            delete_cmd = ["kubectl", "delete", resource, "-n", cleanup_namespace, "--ignore-not-found"]
                            delete_result = subprocess.run(
                                delete_cmd,
                                capture_output=True,
                                text=True,
                                timeout=60,
                                env=env,
                                cwd=cwd
                            )
                            if delete_result.returncode == 0:
                                deleted_resources.append(resource)
                        except Exception:
                            pass  # Continue with other resources
            except Exception:
                pass  # Continue with other resource types
        
        if deleted_resources:
            output_lines.append(f"✓ Deleted {len(deleted_resources)} resource(s) from namespace '{cleanup_namespace}': {', '.join(deleted_resources[:5])}")
            if len(deleted_resources) > 5:
                output_lines.append(f"  ... and {len(deleted_resources) - 5} more")
        else:
            output_lines.append(f"ℹ️  No resources found with release label in namespace '{cleanup_namespace}' (may already be cleaned up)")
        
        return True, "\n".join(output_lines)

    # Fallback if the namespace-cleanup loop yielded no explicit return above.
    return True, "\n".join(output_lines)


def _execute_create_kubeconfig_secret(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Create a Kubernetes Secret containing kubeconfig for Headlamp"""
    secret_name = task_params.get("secret_name", "headlamp-kubeconfig")
    namespace = task_params.get("namespace", "default")
    
    # Generate kubeconfig content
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
    
    # Create secret using kubectl
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    # Create secret YAML
    import base64
    kubeconfig_b64 = base64.b64encode(kubeconfig_content.encode()).decode()
    
    secret_yaml = f"""apiVersion: v1
kind: Secret
metadata:
  name: {secret_name}
  namespace: {namespace}
type: Opaque
data:
  config: {kubeconfig_b64}
"""
    
    # Write to temp file and apply
    import tempfile
    fd, temp_file = tempfile.mkstemp(suffix='.yaml', prefix='kubeconfig-secret-')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(secret_yaml)
        
        # Apply the secret
        cmd = ["kubectl", "apply", "-f", temp_file]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            env=env
        )
        
        # Clean up temp file
        try:
            os.unlink(temp_file)
        except Exception:
            pass
        
        if result.returncode == 0:
            return True, f"Kubeconfig secret '{secret_name}' created successfully in namespace '{namespace}'"
        else:
            return False, result.stderr or result.stdout
    except Exception as e:
        if os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception:
                pass
        return False, f"Error creating kubeconfig secret: {str(e)}"


def _execute_create_service_account(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Create a ServiceAccount. Idempotent (AlreadyExists treated as success)."""
    service_account = task_params.get("service_account")
    namespace = task_params.get("namespace")
    if not service_account:
        return False, "service_account not specified for create_service_account task"
    if not namespace:
        return False, "namespace not specified for create_service_account task"
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    cmd = ["kubectl", "-n", namespace, "create", "serviceaccount", service_account]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
        if result.returncode == 0:
            return True, f"ServiceAccount '{service_account}' created in namespace '{namespace}'"
        if "AlreadyExists" in (result.stderr or "") or "already exists" in (result.stderr or "").lower():
            return True, f"ServiceAccount '{service_account}' already exists in namespace '{namespace}'"
        return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_create_cluster_role_binding(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Create a ClusterRoleBinding for a service account. Idempotent (AlreadyExists treated as success)."""
    name = task_params.get("name")
    service_account = task_params.get("service_account")
    namespace = task_params.get("namespace")
    cluster_role = task_params.get("cluster_role")
    if not name:
        return False, "name not specified for create_cluster_role_binding task"
    if not service_account:
        return False, "service_account not specified for create_cluster_role_binding task"
    if not namespace:
        return False, "namespace not specified for create_cluster_role_binding task"
    if not cluster_role:
        return False, "cluster_role not specified for create_cluster_role_binding task"
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    cmd = [
        "kubectl", "create", "clusterrolebinding", name,
        f"--serviceaccount={namespace}:{service_account}",
        f"--clusterrole={cluster_role}",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
        if result.returncode == 0:
            return True, f"ClusterRoleBinding '{name}' created"
        if "AlreadyExists" in (result.stderr or "") or "already exists" in (result.stderr or "").lower():
            return True, f"ClusterRoleBinding '{name}' already exists"
        return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error: {str(e)}"


def _execute_get_service_account_token(task_params: Dict[str, Any], cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """Generate a Service Account token using kubectl create token"""
    service_account_name = task_params.get("service_account", "headlamp")
    namespace = task_params.get("namespace", "default")
    
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    
    # Execute kubectl create token
    cmd = ["kubectl", "create", "token", service_account_name, "-n", namespace]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=env
        )
        
        if result.returncode == 0:
            token = result.stdout.strip()
            return True, token
        else:
            return False, result.stderr or result.stdout
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except FileNotFoundError:
        return False, "kubectl command not found. Please install kubectl."
    except Exception as e:
        return False, f"Error generating token: {str(e)}"


def _get_keycloak_admin_token(keycloak_url: str, admin_user: str, admin_password: str, http_client) -> Optional[str]:
    """Get admin token, returns token string or None."""
    try:
        response = http_client.post(
            f"{keycloak_url}/realms/master/protocol/openid-connect/token",
            data={"client_id": "admin-cli", "username": admin_user, "password": admin_password, "grant_type": "password"},
            timeout=15,
        )
        if response.status_code == 200:
            return response.json()["access_token"]
    except Exception:
        pass
    return None


def _get_keycloak_secret_password(cluster_api_url: str, cluster_token: str, secret_name: str, namespace: str, secret_key: str) -> Optional[str]:
    """Read Keycloak admin password from K8s Secret."""
    import base64
    try:
        kube_config = client.Configuration()
        kube_config.host = cluster_api_url
        kube_config.api_key_prefix['authorization'] = 'Bearer'
        kube_config.api_key['authorization'] = cluster_token
        kube_config.verify_ssl = False
        with client.ApiClient(kube_config) as api_client:
            v1 = client.CoreV1Api(api_client)
            secret = v1.read_namespaced_secret(secret_name, namespace)
            data = secret.data or {}
            if secret_key in data:
                return base64.b64decode(data[secret_key]).decode()
    except Exception:
        pass
    return None


def _resolve_keycloak_url(
    keycloak_url: str,
    service_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
    log_fn,
) -> str:
    """Return keycloak_url with hostname replaced by K8s ClusterIP if DNS fails."""
    import socket
    from urllib.parse import urlparse
    parsed = urlparse(keycloak_url)
    hostname = parsed.hostname
    try:
        socket.getaddrinfo(hostname, None)
        return keycloak_url
    except socket.gaierror:
        log_fn(f"DNS lookup failed for '{hostname}', resolving ClusterIP via K8s...")
        try:
            kube_cfg = client.Configuration()
            kube_cfg.host = cluster_api_url
            kube_cfg.api_key_prefix['authorization'] = 'Bearer'
            kube_cfg.api_key['authorization'] = cluster_token
            kube_cfg.verify_ssl = False
            with client.ApiClient(kube_cfg) as api_client:
                svc = client.CoreV1Api(api_client).read_namespaced_service(service_name, namespace)
                cluster_ip = svc.spec.cluster_ip
            port_part = f":{parsed.port}" if parsed.port else ""
            resolved = f"{parsed.scheme}://{cluster_ip}{port_part}{parsed.path}"
            log_fn(f"Resolved to ClusterIP URL: {resolved}")
            return resolved
        except Exception as e:
            log_fn(f"ClusterIP lookup failed ({e}), using original URL")
            return keycloak_url


def _execute_keycloak_bootstrap(
    task_params: Dict[str, Any],
    cluster_api_url: str,
    cluster_token: str,
    log_callback: Optional[Callable[[str], None]] = None,
    db: Optional["Session"] = None,
) -> Tuple[bool, str]:
    """Bootstrap Keycloak: create realm, OIDC client, roles, and default admin user."""
    import httpx

    def log(msg: str):
        if log_callback:
            log_callback(msg)

    keycloak_url = task_params.get("keycloak_url", "").rstrip("/")
    admin_user = task_params.get("admin_user", "admin")
    admin_password = task_params.get("admin_password", "")
    realm_name = task_params.get("realm_name", "weaverai")
    client_id = task_params.get("client_id", "weaverai-platform")
    platform_url = task_params.get("platform_url", "").rstrip("/")
    default_admin_user = task_params.get("default_admin_user", "admin")
    default_admin_password = task_params.get("default_admin_password", "")

    if not keycloak_url:
        return False, "keycloak_url not specified"
    if not default_admin_password:
        return False, "default_admin_password not specified"

    default_ns = task_params.get("namespace") or (get_default_namespace(db) if db is not None else "platform")

    # If the keycloak_url uses a K8s internal hostname that doesn't resolve from outside
    # the cluster (e.g. backend running in Docker on the host), fall back to the service
    # ClusterIP obtained from the K8s API.
    keycloak_url = _resolve_keycloak_url(
        keycloak_url,
        task_params.get("release_name", "keycloak"),
        default_ns,
        cluster_api_url,
        cluster_token,
        log,
    )

    with httpx.Client(verify=False, timeout=30) as http:
        # 1. Wait for Admin API to be ready and obtain admin token.
        #    rollout task already waited for pod readiness; this loop handles the brief
        #    delay until the Admin API accepts requests. Tries user-provided password first,
        #    then bitnami K8s Secret fallback on each attempt.
        log("Waiting for Keycloak Admin API to be ready...")
        token = None
        for attempt in range(1, 31):
            if admin_password:
                token = _get_keycloak_admin_token(keycloak_url, admin_user, admin_password, http)
            if token is None and cluster_api_url and cluster_token:
                actual_password = _get_keycloak_secret_password(
                    cluster_api_url, cluster_token,
                    secret_name=task_params.get("release_name", "keycloak"),
                    namespace=default_ns,
                    secret_key="admin-password",
                )
                if actual_password:
                    token = _get_keycloak_admin_token(keycloak_url, admin_user, actual_password, http)
            if token is not None:
                log("Keycloak Admin API ready, token obtained.")
                break
            log(f"Attempt {attempt}/30: Admin API not ready yet, retrying in 10s...")
            time.sleep(10)

        if token is None:
            return False, "Failed to obtain admin token (tried user-provided password and K8s Secret fallback)"

        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        # 3. Create realm
        log(f"Creating realm '{realm_name}'...")
        try:
            resp = http.post(
                f"{keycloak_url}/admin/realms",
                json={"realm": realm_name, "enabled": True, "accessTokenLifespan": 1800},
                headers=headers,
            )
            if resp.status_code == 409:
                log(f"Realm '{realm_name}' already exists, skipping.")
            elif resp.status_code in (201, 204):
                log(f"Realm '{realm_name}' created.")
            else:
                return False, f"Failed to create realm: {resp.status_code} {resp.text}"
        except Exception as e:
            return False, f"Error creating realm: {e}"

        # 4. Create OIDC client
        log(f"Creating client '{client_id}'...")
        try:
            client_payload = {
                "clientId": client_id,
                "enabled": True,
                "publicClient": True,
                "standardFlowEnabled": True,
                "implicitFlowEnabled": False,
                "directAccessGrantsEnabled": False,
                "attributes": {
                    "pkce.code.challenge.method": "S256",
                    # Post-logout returns to the app origin (bare origin, not /auth/callback);
                    # "##"-separated per Keycloak. Without this, signoutRedirect() is rejected.
                    "post.logout.redirect.uris": "##".join([
                        platform_url, "http://localhost:5173", "http://localhost:3000",
                    ]),
                },
                "redirectUris": [
                    f"{platform_url}/auth/callback",
                    "http://localhost:5173/auth/callback",
                    "http://localhost:3000/auth/callback",
                ],
                "webOrigins": [platform_url, "http://localhost:5173", "http://localhost:3000"],
                "protocol": "openid-connect",
            }
            resp = http.post(
                f"{keycloak_url}/admin/realms/{realm_name}/clients",
                json=client_payload,
                headers=headers,
            )
            if resp.status_code == 409:
                log(f"Client '{client_id}' already exists, updating redirect URIs...")
                r = http.get(
                    f"{keycloak_url}/admin/realms/{realm_name}/clients",
                    params={"clientId": client_id},
                    headers=headers,
                )
                if r.status_code == 200 and r.json():
                    existing = r.json()[0]
                    existing_uris = set(existing.get("redirectUris", []))
                    new_uris = set(client_payload.get("redirectUris", []))
                    merged = list(existing_uris | new_uris)
                    http.put(
                        f"{keycloak_url}/admin/realms/{realm_name}/clients/{existing['id']}",
                        json={**existing, "redirectUris": merged},
                        headers=headers,
                    )
                    log(f"Updated redirect URIs for client '{client_id}'.")
            elif resp.status_code in (201, 204):
                log(f"Client '{client_id}' created.")
            else:
                return False, f"Failed to create client: {resp.status_code} {resp.text}"
        except Exception as e:
            return False, f"Error creating client: {e}"

        # 5. Create roles
        for role_name in ("weaverai-admin", "weaverai-viewer"):
            log(f"Creating role '{role_name}'...")
            try:
                resp = http.post(
                    f"{keycloak_url}/admin/realms/{realm_name}/roles",
                    json={"name": role_name},
                    headers=headers,
                )
                if resp.status_code == 409:
                    log(f"Role '{role_name}' already exists, skipping.")
                elif resp.status_code in (201, 204):
                    log(f"Role '{role_name}' created.")
                else:
                    return False, f"Failed to create role '{role_name}': {resp.status_code} {resp.text}"
            except Exception as e:
                return False, f"Error creating role '{role_name}': {e}"

        # 6. Create default admin user
        log(f"Creating default admin user '{default_admin_user}'...")
        try:
            user_payload = {
                "username": default_admin_user,
                "enabled": True,
                "credentials": [{"type": "password", "value": default_admin_password, "temporary": False}],
            }
            resp = http.post(
                f"{keycloak_url}/admin/realms/{realm_name}/users",
                json=user_payload,
                headers=headers,
            )
            if resp.status_code == 409:
                log(f"User '{default_admin_user}' already exists, skipping.")
            elif resp.status_code in (201, 204):
                log(f"User '{default_admin_user}' created.")
            else:
                return False, f"Failed to create user: {resp.status_code} {resp.text}"
        except Exception as e:
            return False, f"Error creating user: {e}"

        # 7. Assign weaverai-admin role to default admin user
        log(f"Assigning 'weaverai-admin' role to '{default_admin_user}'...")
        try:
            # Get user ID
            resp = http.get(
                f"{keycloak_url}/admin/realms/{realm_name}/users",
                params={"username": default_admin_user, "exact": "true"},
                headers=headers,
            )
            if resp.status_code != 200 or not resp.json():
                return False, f"Could not find user '{default_admin_user}': {resp.status_code} {resp.text}"
            user_id = resp.json()[0]["id"]

            # Get role ID
            resp = http.get(
                f"{keycloak_url}/admin/realms/{realm_name}/roles/weaverai-admin",
                headers=headers,
            )
            if resp.status_code != 200:
                return False, f"Could not find role 'weaverai-admin': {resp.status_code} {resp.text}"
            role = resp.json()

            # Assign role
            resp = http.post(
                f"{keycloak_url}/admin/realms/{realm_name}/users/{user_id}/role-mappings/realm",
                json=[role],
                headers=headers,
            )
            if resp.status_code in (200, 204, 409):
                log(f"Role 'weaverai-admin' assigned to '{default_admin_user}'.")
            else:
                return False, f"Failed to assign role: {resp.status_code} {resp.text}"
        except Exception as e:
            return False, f"Error assigning role: {e}"

    return True, "Keycloak bootstrap completed successfully"


def _execute_keycloak_register_client(
    task_params: Dict[str, Any],
    cluster_api_url: str,
    cluster_token: str,
    log_callback=None,
    db: Optional["Session"] = None,
) -> Tuple[bool, str]:
    """Register a confidential OIDC client in Keycloak and store secret in K8s."""
    import base64
    import httpx

    log = log_callback if log_callback else lambda m: None

    # Extract params
    client_id = task_params.get("client_id", "")
    redirect_uris = task_params.get("redirect_uris", [])
    secret_name = task_params.get("secret_name", "")
    keycloak_external_url = task_params.get("keycloak_external_url", "").rstrip("/")
    realm = task_params.get("realm", "weaverai")
    default_ns = task_params.get("namespace") or (get_default_namespace(db) if db is not None else "platform")
    namespace = default_ns
    keycloak_service_name = task_params.get("keycloak_service_name", "keycloak")
    keycloak_namespace = task_params.get("keycloak_namespace") or default_ns
    # Helm release the secret belongs to — labels it so config backups pick it up.
    release = task_params.get("release", "")

    if not client_id or not secret_name or not keycloak_external_url:
        return False, "client_id, secret_name, and keycloak_external_url are required"

    if isinstance(redirect_uris, str):
        redirect_uris = [redirect_uris]

    try:
        # Resolve internal URL (for admin API calls)
        internal_url = f"http://{keycloak_service_name}.{keycloak_namespace}.svc.cluster.local"
        resolved_url = _resolve_keycloak_url(
            internal_url, keycloak_service_name, keycloak_namespace,
            cluster_api_url, cluster_token, log
        )

        # Get admin token (3 attempts x 5s — Keycloak should already be running)
        admin_token = None
        for attempt in range(3):
            try:
                with httpx.Client(verify=False, timeout=10) as http:
                    admin_password = _get_keycloak_secret_password(
                        cluster_api_url, cluster_token, keycloak_service_name, keycloak_namespace, "admin-password"
                    ) or "admin"
                    admin_token = _get_keycloak_admin_token(resolved_url, "admin", admin_password, http)
                    if admin_token:
                        break
            except Exception:
                pass
            if attempt < 2:
                time.sleep(5)

        if not admin_token:
            log("Keycloak not reachable, skipping SSO client registration")
            return True, "Keycloak not reachable, SSO registration skipped"

        headers = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}

        with httpx.Client(verify=False, timeout=15) as http:
            # Create/update confidential OIDC client
            client_payload = {
                "clientId": client_id,
                "enabled": True,
                "publicClient": False,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "redirectUris": redirect_uris,
                "webOrigins": ["+"],
                "protocol": "openid-connect",
            }
            resp = http.post(
                f"{resolved_url}/admin/realms/{realm}/clients",
                json=client_payload,
                headers=headers,
            )

            if resp.status_code == 409:
                # Client exists — update redirect URIs
                r = http.get(
                    f"{resolved_url}/admin/realms/{realm}/clients",
                    params={"clientId": client_id},
                    headers=headers,
                )
                if r.status_code == 200 and r.json():
                    existing = r.json()[0]
                    existing_uris = set(existing.get("redirectUris", []))
                    merged = list(existing_uris | set(redirect_uris))
                    http.put(
                        f"{resolved_url}/admin/realms/{realm}/clients/{existing['id']}",
                        json={**existing, "redirectUris": merged},
                        headers=headers,
                    )
                    log(f"Updated existing client '{client_id}' with merged redirect URIs")
            elif resp.status_code not in (200, 201):
                log(f"Failed to create client '{client_id}': {resp.status_code} {resp.text[:200]}")
                return True, f"SSO client creation failed ({resp.status_code}), skipping"
            else:
                log(f"Created OIDC client '{client_id}'")

            # Get client UUID
            r = http.get(
                f"{resolved_url}/admin/realms/{realm}/clients",
                params={"clientId": client_id},
                headers=headers,
            )
            if r.status_code != 200 or not r.json():
                return True, f"Could not find client '{client_id}' after creation"
            client_uuid = r.json()[0]["id"]

            # Get client secret
            r = http.get(
                f"{resolved_url}/admin/realms/{realm}/clients/{client_uuid}/client-secret",
                headers=headers,
            )
            client_secret = r.json().get("value", "") if r.status_code == 200 else ""

            # Regenerate if empty
            if not client_secret:
                r = http.post(
                    f"{resolved_url}/admin/realms/{realm}/clients/{client_uuid}/client-secret",
                    headers=headers,
                )
                client_secret = r.json().get("value", "") if r.status_code == 200 else ""

            if not client_secret:
                return True, f"Could not obtain client secret for '{client_id}', SSO skipped"

            realm_url = f"{keycloak_external_url}/realms/{realm}"

        # Store credentials in K8s Secret
        kube_cfg = client.Configuration()
        kube_cfg.host = cluster_api_url
        kube_cfg.api_key_prefix['authorization'] = 'Bearer'
        kube_cfg.api_key['authorization'] = cluster_token
        kube_cfg.verify_ssl = False

        secret_data = {
            "OAUTH_CLIENT_ID": base64.b64encode(client_id.encode()).decode(),
            "OAUTH_CLIENT_SECRET": base64.b64encode(client_secret.encode()).decode(),
            "KEYCLOAK_REALM_URL": base64.b64encode(realm_url.encode()).decode(),
        }
        secret_body = client.V1Secret(
            metadata=client.V1ObjectMeta(
                name=secret_name,
                namespace=namespace,
                labels={"app.kubernetes.io/instance": release} if release else None,
            ),
            type="Opaque",
            data=secret_data,
        )

        with client.ApiClient(kube_cfg) as api_client:
            v1 = client.CoreV1Api(api_client)
            try:
                v1.create_namespaced_secret(namespace, secret_body)
                log(f"Created K8s Secret '{secret_name}' with OIDC credentials")
            except Exception as e:
                if hasattr(e, 'status') and e.status == 409:
                    v1.replace_namespaced_secret(secret_name, namespace, secret_body)
                    log(f"Updated K8s Secret '{secret_name}' with OIDC credentials")
                else:
                    raise

        return True, f"Registered OIDC client '{client_id}', credentials in K8s Secret '{secret_name}'"

    except Exception as e:
        log(f"keycloak_register_client error: {e}")
        return True, f"SSO client registration skipped: {e}"


def _create_kubeconfig(api_url: str, token: str) -> str:
    """
    Create a temporary kubeconfig file for kubectl/helm commands.
    
    Returns:
        Path to temporary kubeconfig file
    """
    import tempfile
    
    # Create temporary kubeconfig file
    kubeconfig_content = f"""apiVersion: v1
kind: Config
clusters:
- cluster:
    server: {api_url}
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

