from app.k8s_tls import K8S_VERIFY_SSL
import threading
import time
import subprocess
import json
import re
from concurrent.futures import ThreadPoolExecutor, Future
from typing import Any, Dict, Optional, Tuple, Literal
from datetime import datetime
from datetime import datetime
from sqlalchemy.orm import Session
from app import models
from app.services import component_service
from app.services.pipeline_parser import UI_HTTPROUTE_NAME_VARIABLE
from app.services.platform_settings_service import get_default_namespace
import logging

logger = logging.getLogger(__name__)

# Thread pool for concurrent installations
_executor = ThreadPoolExecutor(max_workers=5, thread_name_prefix="install")

# Locks per component to prevent duplicate installations
_component_locks: Dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()

# Track running installations
_running_installations: Dict[str, Future] = {}


def _extract_immutable_pvc_names(logs: str) -> list[str]:
    """Extract PVC names from immutable PVC upgrade error logs."""
    if not logs:
        return []
    matches = re.findall(
        r'PersistentVolumeClaim "([^"]+)" is invalid: spec: Forbidden: spec is immutable',
        logs
    )
    # Preserve order while removing duplicates
    seen = set()
    ordered = []
    for name in matches:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _safe_delete_pending_unbound_pvc(namespace: str, pvc_name: str) -> Tuple[bool, str]:
    """
    Delete only Pending + unbound PVCs to avoid data loss.
    Returns (deleted, message).
    """
    try:
        get_cmd = ["kubectl", "get", "pvc", pvc_name, "-n", namespace, "-o", "json"]
        result = subprocess.run(get_cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            return False, f"PVC {pvc_name}: not found or unreadable"

        pvc_obj = json.loads(result.stdout)
        phase = ((pvc_obj.get("status") or {}).get("phase")) or ""
        volume_name = ((pvc_obj.get("spec") or {}).get("volumeName")) or ""

        if phase != "Pending":
            return False, f"PVC {pvc_name}: skipped (phase={phase}, not Pending)"
        if volume_name:
            return False, f"PVC {pvc_name}: skipped (bound to volume {volume_name})"

        del_cmd = ["kubectl", "delete", "pvc", pvc_name, "-n", namespace]
        del_result = subprocess.run(del_cmd, capture_output=True, text=True, timeout=30)
        if del_result.returncode != 0:
            stderr = (del_result.stderr or "").strip()
            return False, f"PVC {pvc_name}: delete failed ({stderr})"
        return True, f"PVC {pvc_name}: deleted (pending/unbound)"
    except Exception as e:
        return False, f"PVC {pvc_name}: delete check failed ({str(e)})"


def _annotate_pvc_helm_keep(
    namespace: str,
    pvc_name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> None:
    """Prevent Helm from deleting data PVCs dropped from newer chart templates."""
    try:
        from app.services.task_executor import _create_kubeconfig

        env = __import__("os").environ.copy()
        env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
        subprocess.run(
            [
                "kubectl",
                "annotate",
                "pvc",
                pvc_name,
                "-n",
                namespace,
                "helm.sh/resource-policy=keep",
                "--overwrite",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
    except Exception as e:
        logger.warning("Could not annotate PVC %s/%s with helm keep: %s", namespace, pvc_name, e)


def _get_component_lock(component_name: str) -> threading.Lock:
    """Get or create a lock for a component"""
    with _locks_lock:
        if component_name not in _component_locks:
            _component_locks[component_name] = threading.Lock()
        return _component_locks[component_name]


def start_installation(
    db: Session,
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    component_type: str = "components",
    allow_reinstall: bool = False,
    reinstall_strategy: Literal["upgrade", "full_reinstall", "httproute_only"] = "upgrade",
    rollout_filename: Optional[str] = None,
    audit: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Start an installation in a background thread.
    
    Args:
        db: Database session
        component_name: Name of the component
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        variables: Dictionary of variable values
        component_type: Type of component ('common-bs' or 'databases-catalog')
    
    Returns:
        True if installation was started, False if already running
    """
    component_lock = _get_component_lock(component_name)
    
    # Try to acquire lock (non-blocking check)
    if not component_lock.acquire(blocking=False):
        logger.warning(f"Installation already in progress for {component_name} (lock held)")
        return False
    
    try:
        # Clean up stale entries in _running_installations
        if component_name in _running_installations:
            future = _running_installations[component_name]
            if future.done():
                # Remove completed/failed installations
                del _running_installations[component_name]
                logger.info(f"Cleaned up stale installation entry for {component_name}")
            else:
                logger.warning(f"Installation already in progress for {component_name} (future running)")
                component_lock.release()
                return False
        
        # Check for stuck installation state in database
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        
        if component and component.installation_state == "installing":
            # Check if installation is actually stuck (started more than 1 hour ago with no progress)
            if component.installation_started_at:
                time_since_start = (datetime.utcnow() - component.installation_started_at).total_seconds()
                if time_since_start > 3600:  # 1 hour
                    logger.warning(f"Found stuck installation for {component_name} (started {time_since_start}s ago), clearing state")
                    component.installation_state = "failed"
                    component.installation_error = "Installation was stuck and has been reset"
                    component.installation_progress = 0
                    db.commit()
        
        if not component:
            # Get component info from generic component catalog.
            component_info = component_service.get_component_info(component_name, component_type)
            
            if not component_info:
                component_lock.release()
                logger.warning(f"Component '{component_name}' not found")
                return False
            
            component = models.InfrastructureComponent(
                name=component_name,
                version=component_info.get("version") or "0.0.0",
                description=component_info.get("description"),
                status="uninstalled"
            )
            db.add(component)
        
        # Set installation state
        component.installation_state = "installing"
        component.installation_progress = 0
        component.installation_logs = ""
        component.installation_started_at = datetime.utcnow()
        component.installation_completed_at = None
        component.installation_error = None
        # Persist main UI HTTPRoute choice immediately so sidebar / URL resolution works even if
        # finalize_component_install_database later misses __UI_HTTPROUTE_NAME__ in variables.
        if variables:
            raw_ui = variables.get(UI_HTTPROUTE_NAME_VARIABLE)
            if isinstance(raw_ui, str) and raw_ui.strip():
                component.ui_httproute_name = raw_ui.strip()
        db.commit()
        
        # Start installation in background thread
        future = _executor.submit(
            _run_installation,
            component_name,
            cluster_api_url,
            cluster_token,
            variables,
            component_type,
            allow_reinstall,
            reinstall_strategy,
            rollout_filename,
            audit,
        )
        
        _running_installations[component_name] = future
        
        logger.info(f"Started background installation for {component_name}")
        return True
        
    except Exception as e:
        logger.error(f"Error starting installation for {component_name}: {str(e)}", exc_info=True)
        component_lock.release()
        return False


def _run_installation(
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    component_type: str,
    allow_reinstall: bool = False,
    reinstall_strategy: Literal["upgrade", "full_reinstall", "httproute_only"] = "upgrade",
    rollout_filename: Optional[str] = None,
    audit: Optional[Dict[str, Any]] = None,
):
    """Run installation in background thread"""
    from app.database import SessionLocal
    
    db = SessionLocal()
    component_lock = _get_component_lock(component_name)
    
    try:
        logger.info(f"Running installation for {component_name} in background thread")
        
        # Update progress: starting
        _update_installation_progress(db, component_name, 5, "Starting installation...")
        
        # We need to modify install_component to accept a progress callback
        # For now, we'll update progress at key stages
        # Execute installation with progress tracking
        success, logs, service_account_token = _install_with_progress(
            db=db,
            component_name=component_name,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            variables=variables,
            component_type=component_type,
            allow_reinstall=allow_reinstall,
            reinstall_strategy=reinstall_strategy,
            rollout_filename=rollout_filename,
        )
        
        # Update final state
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        
        if component:
            if success:
                component.installation_state = "completed"
                component.installation_progress = 100
                # Don't update status field - it's now checked from Kubernetes
                component.installation_completed_at = datetime.utcnow()
                component.installation_error = None
                # Persist namespace, httproute_hostname, and has_ui from install vars/pipeline
                if variables.get("NAMESPACE"):
                    component.namespace = variables["NAMESPACE"]
                if variables.get("HTTPROUTE_HOSTNAME"):
                    component.httproute_hostname = variables["HTTPROUTE_HOSTNAME"]
                logger.info(f"Installation completed successfully for {component_name}")
                if audit:
                    from app.services import app_history_service
                    app_history_service.record_install_event(
                        db,
                        app_name=component_name,
                        kind=audit.get("kind") or app_history_service.kind_for_component_type(component_type),
                        action=audit.get("action") or "install",
                        actor=audit.get("actor"),
                        variables=variables,
                        chart_version=component.version,
                    )
            else:
                component.installation_state = "failed"
                component.installation_progress = 0
                # Extract meaningful error message from logs
                error_message = "Installation failed"
                if logs:
                    # Try to extract the most relevant error line
                    log_lines = logs.split('\n')
                    # Look for error indicators
                    error_lines = [line for line in log_lines if line.strip() and 
                                  ('error' in line.lower() or 'failed' in line.lower() or 
                                   'exit code' in line.lower() or '✗' in line or
                                   'ERROR:' in line or 'Error:' in line)]
                    if error_lines:
                        # Get the last meaningful error line
                        error_message = error_lines[-1].strip()
                        # If it's too long, truncate it
                        if len(error_message) > 200:
                            error_message = error_message[:197] + "..."
                    else:
                        # If no clear error line, use the last non-empty line
                        non_empty_lines = [line.strip() for line in log_lines if line.strip()]
                        if non_empty_lines:
                            error_message = non_empty_lines[-1]
                            if len(error_message) > 200:
                                error_message = error_message[:197] + "..."
                component.installation_error = error_message
                component.installation_completed_at = datetime.utcnow()
                logger.error(f"Installation failed for {component_name}: {error_message}\nFull logs: {logs}")
            
            # Append final logs
            if component.installation_logs:
                component.installation_logs += f"\n\n=== Installation {'Completed' if success else 'Failed'} ===\n{logs}"
            else:
                component.installation_logs = logs
            
            db.commit()
        
    except Exception as e:
        error_msg = str(e)
        logger.error(f"Error in background installation for {component_name}: {error_msg}", exc_info=True)
        try:
            component = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == component_name
            ).first()
            if component:
                component.installation_state = "failed"
                component.installation_error = f"Installation error: {error_msg}"
                component.installation_completed_at = datetime.utcnow()
                # Try to preserve any existing logs
                if not component.installation_logs:
                    component.installation_logs = f"Installation failed with error: {error_msg}"
                db.commit()
        except:
            pass
    finally:
        db.close()
        # Remove from running installations
        if component_name in _running_installations:
            del _running_installations[component_name]
        # Release lock
        component_lock.release()
        logger.info(f"Installation thread completed for {component_name}")


def _update_installation_progress(db: Session, component_name: str, progress: int, log_message: str = ""):
    """Update installation progress and append logs"""
    try:
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        
        if component:
            component.installation_progress = progress
            if log_message:
                if component.installation_logs:
                    component.installation_logs += f"\n{log_message}"
                else:
                    component.installation_logs = log_message
            db.commit()
    except Exception as e:
        logger.error(f"Error updating installation progress: {str(e)}")


def _install_with_progress(
    db: Session,
    component_name: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    component_type: str,
    allow_reinstall: bool = False,
    reinstall_strategy: Literal["upgrade", "full_reinstall", "httproute_only"] = "upgrade",
    rollout_filename: Optional[str] = None,
) -> Tuple[bool, str, Optional[str]]:
    """Install component with progress tracking and real-time log streaming"""
    from app.services import component_service
    
    # Define log callback for real-time streaming
    def log_callback(log_message: str):
        """Callback to stream logs to database in real-time"""
        try:
            component = db.query(models.InfrastructureComponent).filter(
                models.InfrastructureComponent.name == component_name
            ).first()
            
            if component:
                if component.installation_logs:
                    component.installation_logs += log_message
                else:
                    component.installation_logs = log_message
                # Commit immediately for real-time streaming
                db.commit()
                # Flush to ensure it's written
                db.flush()
        except Exception as e:
            logger.error(f"Error updating logs in callback: {str(e)}")
            # Don't fail the installation if log callback fails
            pass
    
    # Update progress: validating
    _update_installation_progress(db, component_name, 10, "Validating component...")
    
    # Check if component exists in the generic catalog.
    component_info = component_service.get_component_info(component_name, component_type)
    
    if not component_info:
        _update_installation_progress(db, component_name, 0, f"Error: Component '{component_name}' not found")
        return False, f"Component '{component_name}' not found", None
    
    # Update progress: checking existing installation
    _update_installation_progress(db, component_name, 15, "Checking for existing installation...")
    
    # Check if already installed by checking Kubernetes (not database)
    try:
        from kubernetes import client
        from app.services.cluster_service import get_current_cluster_info
        from app.services import component_service
        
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
            is_installed = component_service.check_component_installed_by_type(api_client, component_name, component_type, db=db)
            
            if is_installed and not allow_reinstall:
                _update_installation_progress(db, component_name, 0, f"Error: Component '{component_name}' is already installed in Kubernetes")
                return False, f"Component '{component_name}' is already installed", None
    except Exception as e:
        logger.warning(f"Could not check if component is installed: {str(e)}, continuing with installation")
    
    # Update progress: executing pipeline
    _update_installation_progress(db, component_name, 20, "Executing installation pipeline...")
    
    # Execute install/upgrade pipeline with log callback for real-time streaming.
    # For values edits we allow re-running install tasks on already installed components.
    if allow_reinstall:
        component_row = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        if component_row and component_row.namespace and "NAMESPACE" not in variables:
            variables = {**variables, "NAMESPACE": component_row.namespace}

        if reinstall_strategy == "full_reinstall":
            _update_installation_progress(db, component_name, 25, "Running uninstall before reinstall...")
            uninstall_success, uninstall_logs = component_service.uninstall_component(
                db=db,
                component_name=component_name,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                variables=variables,
                component_type=component_type,
            )
            if not uninstall_success:
                return False, uninstall_logs, None

            _update_installation_progress(db, component_name, 45, "Uninstall complete. Running reinstall...")
            success, install_logs, service_account_token = component_service.execute_pipeline_yaml(
                component_name=component_name,
                pipeline_type="install",
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                variables=variables,
                component_type=component_type,
                log_callback=log_callback,
                db=db,
            )
            logs = f"{uninstall_logs}\n\n=== Reinstall ===\n{install_logs}"
        elif reinstall_strategy == "httproute_only":
            target_file = rollout_filename or "httproute.yaml"
            _update_installation_progress(db, component_name, 35, f"Applying YAML rollout for {target_file}...")
            success, logs = component_service.execute_yaml_file_rollout(
                component_name=component_name,
                component_type=component_type,
                filename=target_file,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                variables=variables,
                log_callback=log_callback,
                db=db,
            )
            service_account_token = None
        else:
            success, logs, service_account_token = component_service.execute_pipeline_yaml(
                component_name=component_name,
                pipeline_type="install",
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                variables=variables,
                component_type=component_type,
                log_callback=log_callback,
                db=db,
            )

        # Self-heal immutable PVC storage class updates:
        # If rollout fails because PVC storageClassName is immutable, delete only
        # Pending/unbound PVCs and retry once.
        if not success and reinstall_strategy == "upgrade":
            pvc_names = _extract_immutable_pvc_names(logs)
            if pvc_names:
                namespace = variables.get("NAMESPACE") or get_default_namespace(db)
                recovery_logs = [
                    "Detected immutable PVC spec error during upgrade.",
                    f"Namespace: {namespace}",
                ]
                deleted_any = False
                for pvc_name in pvc_names:
                    deleted, msg = _safe_delete_pending_unbound_pvc(namespace, pvc_name)
                    recovery_logs.append(msg)
                    if deleted:
                        deleted_any = True

                if deleted_any:
                    _update_installation_progress(
                        db,
                        component_name,
                        30,
                        "Auto-recovery: deleted pending/unbound PVC(s), retrying rollout..."
                    )
                    retry_success, retry_logs, retry_token = component_service.execute_pipeline_yaml(
                        component_name=component_name,
                        pipeline_type="install",
                        cluster_api_url=cluster_api_url,
                        cluster_token=cluster_token,
                        variables=variables,
                        component_type=component_type,
                        log_callback=log_callback,
                        db=db,
                    )
                    logs = (
                        f"{logs}\n\n=== Auto-recovery ===\n"
                        + "\n".join(recovery_logs)
                        + f"\n\n=== Retry Result ===\n{retry_logs}"
                    )
                    success = retry_success
                    service_account_token = retry_token
                else:
                    logs = (
                        f"{logs}\n\n=== Auto-recovery skipped ===\n"
                        + "\n".join(recovery_logs)
                    )
    else:
        success, logs, service_account_token = component_service.install_component(
            db=db,
            component_name=component_name,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            variables=variables,
            component_type=component_type,
            log_callback=log_callback
        )

    if success:
        release = (variables.get("RELEASE_NAME") or "").strip()
        namespace = (variables.get("NAMESPACE") or get_default_namespace(db)).strip()
        if release:
            _annotate_pvc_helm_keep(namespace, release, cluster_api_url, cluster_token)

    if success and allow_reinstall and reinstall_strategy in ("upgrade", "full_reinstall"):
        try:
            component_service.finalize_component_install_database(
                db,
                component_name,
                component_type,
                cluster_api_url,
                cluster_token,
                dict(variables),
            )
        except Exception as exc:
            logger.error(
                "finalize_component_install_database after reinstall failed for %s: %s",
                component_name,
                exc,
                exc_info=True,
            )

    if success:
        _update_installation_progress(db, component_name, 95, "Installation completed successfully!")
    else:
        _update_installation_progress(db, component_name, 0, f"Installation failed: {logs}")
    
    return success, logs, service_account_token


def get_installation_status(db: Session, component_name: str) -> Optional[Dict]:
    """Get current installation status from database"""
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == component_name
    ).first()
    
    if not component:
        return None
    
    return {
        "state": component.installation_state,
        "progress": component.installation_progress or 0,
        "logs": component.installation_logs or "",
        "started_at": component.installation_started_at.isoformat() if component.installation_started_at else None,
        "completed_at": component.installation_completed_at.isoformat() if component.installation_completed_at else None,
        "error": component.installation_error
    }


def cancel_installation(db: Session, component_name: str) -> bool:
    """Cancel an ongoing installation"""
    if component_name not in _running_installations:
        return False
    
    future = _running_installations[component_name]
    if future.done():
        return False
    
    # Cancel the future (note: this won't stop the thread, but we can mark it as cancelled)
    cancelled = future.cancel()
    
    if cancelled or not future.done():
        # Update database state
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        
        if component:
            component.installation_state = "cancelled"
            component.installation_completed_at = datetime.utcnow()
            if component.installation_logs:
                component.installation_logs += "\n\n=== Installation Cancelled ==="
            db.commit()
    
    return True


def _check_helm_conflicts(release_name: str, namespace: str, cluster_api_url: str, cluster_token: str) -> Tuple[bool, str]:
    """
    Check for Helm operation conflicts and resolve them.
    
    Returns:
        Tuple[bool, str]: (success, message)
    """
    import subprocess
    import os
    import tempfile
    
    # Create kubeconfig (same as task_executor)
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
    
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path
    
    try:
        # Check helm status
        status_cmd = ["helm", "status", release_name, "-n", namespace]
        try:
            result = subprocess.run(
                status_cmd,
                capture_output=True,
                text=True,
                timeout=30,
                env=env
            )
            
            if result.returncode == 0:
                status_output = result.stdout.lower()
                # Check for pending states
                if "pending" in status_output or "pending-install" in status_output or "pending-upgrade" in status_output:
                    logger.warning(f"Helm release {release_name} is in pending state, attempting to resolve...")
                    
                    # Try to rollback first
                    rollback_cmd = ["helm", "rollback", release_name, "-n", namespace]
                    rollback_result = subprocess.run(
                        rollback_cmd,
                        capture_output=True,
                        text=True,
                        timeout=60,
                        env=env
                    )
                    
                    if rollback_result.returncode == 0:
                        # Wait a bit for rollback to complete
                        time.sleep(5)
                        return True, "Resolved pending Helm operation via rollback"
                    else:
                        # If rollback fails, try to delete and recreate
                        logger.warning(f"Rollback failed, attempting to uninstall stuck release...")
                        uninstall_cmd = ["helm", "uninstall", release_name, "-n", namespace, "--ignore-not-found"]
                        uninstall_result = subprocess.run(
                            uninstall_cmd,
                            capture_output=True,
                            text=True,
                            timeout=60,
                            env=env
                        )
                        
                        if uninstall_result.returncode == 0:
                            time.sleep(3)
                            return True, "Resolved pending Helm operation via uninstall"
                        else:
                            return False, f"Could not resolve Helm conflict: {uninstall_result.stderr}"
            
            return True, "No Helm conflicts detected"
            
        except subprocess.TimeoutExpired:
            return False, "Timeout checking Helm status"
        except FileNotFoundError:
            return False, "Helm command not found"
        except Exception as e:
            return False, f"Error checking Helm conflicts: {str(e)}"
    finally:
        # Clean up temp kubeconfig file
        try:
            if os.path.exists(kubeconfig_path):
                os.unlink(kubeconfig_path)
        except Exception:
            pass
