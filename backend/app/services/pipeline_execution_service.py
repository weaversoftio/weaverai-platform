"""Execute YAML-based install/uninstall pipelines for catalog components.

Public API:
- `execute_pipeline_yaml(...)`: run all tasks of a `pipeline.yaml` install or uninstall block.
- `execute_yaml_file_rollout(...)`: replay matching `apply_yaml` tasks for a single file (e.g. httproute.yaml).

Both call `task_executor.execute_task` per step and stream logs through an optional callback.
"""

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml
from sqlalchemy.orm import Session

from app.services import component_service
from app.services.platform_settings_service import get_default_namespace
from app.services.pipeline_parser import (
    parse_pipeline_yaml,
    parse_values_yaml,
    substitute_variables,
    substitute_variables_in_dict,
)
from app.services.task_executor import execute_task, _create_kubeconfig

logger = logging.getLogger(__name__)


def execute_pipeline_yaml(
    component_name: str,
    pipeline_type: str,  # 'install' or 'uninstall'
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    component_type: str = "common-bs",  # 'common-bs' or 'databases-catalog'
    log_callback: Optional[Callable[[str], None]] = None,
    db: Optional[Session] = None,
) -> Tuple[bool, str, Optional[str]]:
    """Run the named pipeline block (install or uninstall) for a component.

    Returns (success, accumulated_logs, service_account_token_or_none).
    For install: stops on first failure. For uninstall: continues so cleanup proceeds.
    """
    try:
        logger.info(f"execute_pipeline_yaml: {component_name}, type: {pipeline_type}, component_type: {component_type}")

        component_dir = component_service.resolve_component_dir(component_name, component_type)
        logger.info(f"Component directory: {component_dir}")
        if not component_dir or not component_dir.exists():
            logger.error(f"Component directory not found: {component_dir}")
            return False, f"Component directory not found: {component_dir}", None

        try:
            pipeline_data = parse_pipeline_yaml(component_dir)
        except Exception as e:
            logger.error(f"Error parsing pipeline.yaml: {str(e)}", exc_info=True)
            return False, f"Error parsing pipeline.yaml: {str(e)}", None

        tasks = pipeline_data.get(pipeline_type, [])
        if not tasks:
            return False, f"No {pipeline_type} tasks defined in pipeline.yaml", None

        all_variables = _prepare_variables(
            pipeline_data,
            component_dir,
            variables,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            db=db,
        )

        values_file = None
        if pipeline_type == "install":
            values_file = _create_values_file(
                component_dir,
                all_variables,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                pipeline_data=pipeline_data,
                db=db,
            )
            if values_file:
                all_variables["VALUES_FILE"] = values_file

        chart_path = _resolve_chart_path(component_dir, pipeline_data.get("version"))
        if chart_path:
            all_variables["CHART_PATH"] = str(chart_path)
        elif list(component_dir.glob("chart-*.tgz")):
            return False, (
                f"Chart file not found for pipeline version "
                f"{pipeline_data.get('version')!r} in {component_dir}"
            ), None

        all_logs: List[str] = []

        def _append_log(message: str):
            all_logs.append(message)
            if log_callback:
                log_callback(message)

        _append_log(f"Starting {pipeline_type} pipeline for component '{component_name}'\n")
        _append_log(f"Total tasks: {len(tasks)}\n\n")
        service_account_token: Optional[str] = None
        continue_on_failure = pipeline_type == "uninstall"
        failed_tasks: List[Tuple[int, str, str]] = []

        for idx, task in enumerate(tasks, 1):
            task_type = task.get("task", "unknown")
            _append_log(f"[{idx}/{len(tasks)}] Executing task: {task_type}\n")

            substituted_task = substitute_variables_in_dict(task, all_variables)
            task_params = {
                k: v
                for k, v in substituted_task.items()
                if k != "task" and "token" not in k.lower() and "password" not in k.lower()
            }
            if task_params:
                _append_log(f"  Parameters: {task_params}\n")

            success, output = execute_task(
                task=task,
                variables=all_variables,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                component_dir=component_dir,
                log_callback=log_callback,
                db=db,
            )

            if success:
                _append_log(f"✓ Task '{task_type}' completed successfully\n")
            else:
                _append_log(f"✗ Task '{task_type}' failed\n")
                failed_tasks.append((idx, task_type, output))

            if output:
                _append_log(f"{output}\n\n")

            if task_type == "get_service_account_token" and success:
                service_account_token = output.strip()

            if not success:
                logger.error(f"Task {idx} ({task_type}) failed: {output}")
                error_msg = (output or "").strip() or f"Task '{task_type}' failed"
                if output:
                    error_lines = [
                        line
                        for line in output.split("\n")
                        if line.strip()
                        and ("error" in line.lower() or "failed" in line.lower() or "exit code" in line.lower())
                    ]
                    if error_lines:
                        error_msg = error_lines[-1]
                    all_logs.append(f"\n❌ ERROR: {error_msg}\n")

                if not continue_on_failure:
                    return False, "".join(all_logs), None
                _append_log("⚠️  Task failed but continuing with remaining uninstall tasks...\n\n")

        if failed_tasks:
            failed_summary = f"\n⚠️  {len(failed_tasks)} task(s) failed during {pipeline_type}:\n"
            for idx, task_type, _ in failed_tasks:
                failed_summary += f"  - Task {idx} ({task_type})\n"
            _append_log(failed_summary)

            if continue_on_failure:
                _append_log("\n✓ Uninstall completed (some tasks failed but cleanup was attempted)\n")
                return True, "".join(all_logs), service_account_token
            return False, "".join(all_logs), service_account_token

        return True, "".join(all_logs), service_account_token

    except Exception as e:
        logger.error(f"Error in execute_pipeline_yaml for {component_name}: {str(e)}", exc_info=True)
        return False, f"Error executing pipeline: {str(e)}", None


def execute_yaml_file_rollout(
    component_name: str,
    component_type: str,
    filename: str,
    cluster_api_url: str,
    cluster_token: str,
    variables: Dict[str, str],
    log_callback: Optional[Callable[[str], None]] = None,
    apply_only: bool = False,
    db: Optional[Session] = None,
) -> Tuple[bool, str]:
    """Replay matching `apply_yaml` tasks for a single YAML file.

    For files like httproute.yaml: runs the uninstall delete task(s) first, then the install apply task(s).

    apply_only=True skips the delete phase so the manifest is patched in place (idempotent, no
    transient teardown) — used when reconciling an existing route's headers, not switching routes.
    """
    try:
        component_dir = component_service.resolve_component_dir(component_name, component_type)
        if not component_dir or not component_dir.exists():
            return False, f"Component directory not found: {component_dir}"

        pipeline_data = parse_pipeline_yaml(component_dir)
        all_variables = _prepare_variables(
            pipeline_data,
            component_dir,
            variables,
            cluster_api_url=cluster_api_url,
            cluster_token=cluster_token,
            db=db,
        )

        install_tasks = [
            t for t in pipeline_data.get("install", [])
            if t.get("task") == "apply_yaml" and t.get("file") == filename
        ]
        uninstall_tasks = [] if apply_only else [
            t for t in pipeline_data.get("uninstall", [])
            if t.get("task") == "apply_yaml" and t.get("file") == filename and t.get("delete") is True
        ]

        if not install_tasks:
            return False, f"No install apply_yaml task found for file '{filename}'"

        all_logs: List[str] = []

        def _append_log(message: str):
            all_logs.append(message)
            if log_callback:
                log_callback(message)

        _append_log(f"Starting YAML-file rollout for '{component_name}' ({filename})\n")

        for task in uninstall_tasks:
            success, output = execute_task(
                task=task,
                variables=all_variables,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                component_dir=component_dir,
                log_callback=log_callback,
                db=db,
            )
            if output:
                _append_log(f"{output}\n")
            if not success:
                _append_log("Warning: YAML delete task failed; continuing to apply latest manifest.\n")

        for task in install_tasks:
            success, output = execute_task(
                task=task,
                variables=all_variables,
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                component_dir=component_dir,
                log_callback=log_callback,
                db=db,
            )
            if output:
                _append_log(f"{output}\n")
            if not success:
                return False, "".join(all_logs) + f"\nFailed to apply YAML file '{filename}'"

        _append_log("YAML-file rollout completed successfully.\n")
        return True, "".join(all_logs)
    except Exception as e:
        logger.error(f"Error executing YAML file rollout for {component_name}: {str(e)}", exc_info=True)
        return False, f"Error executing YAML file rollout: {str(e)}"


def _compute_weaverai_platform_origin(
    variables: Dict[str, str],
    cluster_api_url: Optional[str],
    cluster_token: Optional[str],
    db: Optional[Session] = None,
) -> Optional[str]:
    """Resolve canonical platform origin for header templates.

    Priority: BASE_DOMAIN var → `https://weaverai.<base>`; else read the cluster's
    `weaverai-frontend-route` HTTPRoute hostname.
    """
    base_domain = (variables.get("BASE_DOMAIN") or "").strip().strip(".")
    if base_domain:
        return f"https://weaverai.{base_domain}"

    if cluster_api_url and cluster_token:
        try:
            from app.services.httproute_service import read_httproute_hostname_from_cluster

            hostname, err_kind, _ = read_httproute_hostname_from_cluster(
                component_name="weaverai",
                namespace=get_default_namespace(db) if db is not None else "platform",
                cluster_api_url=cluster_api_url,
                cluster_token=cluster_token,
                httproute_name="weaverai-frontend-route",
            )
            if hostname and not err_kind:
                return f"https://{hostname.strip()}"
        except Exception:
            pass

    return None


def _prepare_variables(
    pipeline_data: Dict,
    component_dir: Path,
    user_variables: Dict[str, str],
    *,
    cluster_api_url: Optional[str] = None,
    cluster_token: Optional[str] = None,
    db: Optional[Session] = None,
) -> Dict[str, str]:
    """Merge pipeline.yaml var defaults with user overrides; auto-fill WEAVERAI_PLATFORM_ORIGIN."""
    vars_section = pipeline_data.get("vars", {})
    all_vars: Dict[str, str] = {}

    for var_name, var_def in vars_section.items():
        if isinstance(var_def, dict):
            all_vars[var_name] = var_def.get("default", "")
        else:
            all_vars[var_name] = var_def

    all_vars.update(user_variables)

    if not (all_vars.get("WEAVERAI_PLATFORM_ORIGIN") or "").strip():
        origin = _compute_weaverai_platform_origin(all_vars, cluster_api_url, cluster_token, db=db)
        if origin:
            all_vars["WEAVERAI_PLATFORM_ORIGIN"] = origin

    _apply_derived_variables(all_vars, pipeline_data)
    _enrich_optional_cluster_variables(
        all_vars, pipeline_data, cluster_api_url, cluster_token, db=db
    )

    return all_vars


def _apply_derived_variables(all_vars: Dict[str, str], pipeline_data: Dict) -> None:
    """
    Apply pipeline.yaml derived_vars templates (catalog-declared, not app-specific).
    """
    from app.services.pipeline_parser import get_derived_variables

    for target, spec in get_derived_variables(pipeline_data).items():
        if not isinstance(spec, dict):
            continue
        when_empty = spec.get("when_empty", True)
        if when_empty and (all_vars.get(target) or "").strip():
            continue
        template = spec.get("template")
        if not template or not isinstance(template, str):
            continue
        requires = spec.get("requires") or []
        if isinstance(requires, str):
            requires = [requires]
        if any(not (all_vars.get(req) or "").strip() for req in requires):
            continue
        all_vars[target] = substitute_variables(template, all_vars)


def _fetch_gateway_lb_ip(
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Optional[str]:
    """Return the first Gateway status address in namespace, if any."""
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    try:
        proc = subprocess.run(
            [
                "kubectl",
                "get",
                "gateway",
                "-n",
                namespace,
                "-o",
                "jsonpath={.items[0].status.addresses[0].value}",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            return proc.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def _fetch_registry_node_ip(
    cluster_api_url: str,
    cluster_token: str,
) -> Optional[str]:
    """Return a cluster node's InternalIP, for the weaverai-registry.local hostAlias.

    Same lookup gitea/pipeline.yaml runs for act-runner.yaml — the registry is a
    node-level systemd service (install-zot.sh), not a k8s Service, so pods need
    this IP rather than a cluster-DNS name.
    """
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    try:
        proc = subprocess.run(
            [
                "kubectl",
                "get",
                "nodes",
                "-o",
                'jsonpath={.items[0].status.addresses[?(@.type=="InternalIP")].address}',
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            return proc.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def _fetch_webui_secret_from_cluster(
    release_name: str,
    namespace: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Optional[str]:
    """Reuse WEBUI_SECRET_KEY from a running Open WebUI pod (PVC-backed .webui_secret_key)."""
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    pod_name = f"{release_name}-0"
    for remote_path in ("/app/backend/.webui_secret_key", "/app/.webui_secret_key"):
        try:
            proc = subprocess.run(
                [
                    "kubectl",
                    "exec",
                    "-n",
                    namespace,
                    pod_name,
                    "--",
                    "cat",
                    remote_path,
                ],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
            if proc.returncode == 0 and (proc.stdout or "").strip():
                return proc.stdout.strip()
        except (subprocess.TimeoutExpired, OSError):
            pass
    return None


def _enrich_optional_cluster_variables(
    all_vars: Dict[str, str],
    pipeline_data: Dict,
    cluster_api_url: Optional[str],
    cluster_token: Optional[str],
    db: Optional[Session] = None,
) -> None:
    """
    Fill empty install variables from cluster state when declared in pipeline vars.
    """
    declared = set((pipeline_data.get("vars") or {}).keys())
    if not cluster_api_url or not cluster_token:
        return
    fallback_ns = get_default_namespace(db) if db is not None else "platform"
    namespace = (all_vars.get("NAMESPACE") or fallback_ns).strip()

    if "GATEWAY_LB_IP" in declared and not (all_vars.get("GATEWAY_LB_IP") or "").strip():
        lb_ip = _fetch_gateway_lb_ip(namespace, cluster_api_url, cluster_token)
        if lb_ip:
            all_vars["GATEWAY_LB_IP"] = lb_ip

    if "REGISTRY_NODE_IP" in declared and not (all_vars.get("REGISTRY_NODE_IP") or "").strip():
        node_ip = _fetch_registry_node_ip(cluster_api_url, cluster_token)
        if node_ip:
            all_vars["REGISTRY_NODE_IP"] = node_ip

    if "WEBUI_SECRET_KEY" in declared and not (all_vars.get("WEBUI_SECRET_KEY") or "").strip():
        release = (all_vars.get("RELEASE_NAME") or "").strip()
        if release:
            secret = _fetch_webui_secret_from_cluster(
                release, namespace, cluster_api_url, cluster_token
            )
            if secret:
                all_vars["WEBUI_SECRET_KEY"] = secret


def _prune_empty_host_aliases(values_data: Dict[str, Any], variables: Dict[str, str]) -> None:
    """Drop hostAliases entries whose ip substituted to empty (source var unset/unfillable).

    `variables` is unused directly — by the time this runs, substitute_variables_in_dict
    has already resolved each entry's `ip` (e.g. from GATEWAY_LB_IP or REGISTRY_NODE_IP)
    against it, so an empty string here means that var never got filled.
    """
    aliases = values_data.get("hostAliases")
    if not isinstance(aliases, list):
        return
    kept = [a for a in aliases if isinstance(a, dict) and (a.get("ip") or "").strip()]
    if kept:
        values_data["hostAliases"] = kept
    else:
        values_data.pop("hostAliases", None)


# Fields that decide whether an OIDC install is requested (all-or-nothing gate).
# KEYCLOAK_REALM is intentionally excluded: it carries a non-empty default
# (e.g. "weaverai"), so including it would push an otherwise-untouched form into
# the "partial" state and wrongly block no-SSO installs. The realm is still used
# at runtime when SSO is configured.
_OIDC_REQUIRED_INPUTS = (
    "OAUTH_CLIENT_SECRET",
    "KEYCLOAK_AUTH_HOSTNAME",
)
_OIDC_ENV_PREFIXES = ("OAUTH_", "OPENID_")


def _pipeline_declares_oidc(pipeline_data: Dict[str, Any]) -> bool:
    """True when pipeline.yaml exposes OAUTH_CLIENT_SECRET in vars (OIDC install convention)."""
    vars_section = pipeline_data.get("vars") or {}
    return "OAUTH_CLIENT_SECRET" in vars_section


def _oidc_inputs_ready(variables: Dict[str, Any]) -> bool:
    return all((variables.get(field) or "").strip() for field in _OIDC_REQUIRED_INPUTS)


def _oidc_inputs_state(variables: Dict[str, Any]) -> str:
    """Return 'empty', 'ready', or 'partial' for OIDC pipeline inputs."""
    filled = sum(1 for field in _OIDC_REQUIRED_INPUTS if (variables.get(field) or "").strip())
    if filled == 0:
        return "empty"
    if filled == len(_OIDC_REQUIRED_INPUTS):
        return "ready"
    return "partial"


def _is_oidc_env_name(name: str) -> bool:
    return any(name.startswith(prefix) for prefix in _OIDC_ENV_PREFIXES)


def _oidc_env_value_invalid(value: Any) -> bool:
    """True when a substituted OIDC env value is unusable."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return True
    if "$" in stripped:
        return True
    if ":///" in stripped or "/realms//" in stripped:
        return True
    return False


def _extra_env_value_empty(value: Any) -> bool:
    """True if an extraEnvVars value should not be passed to Helm (unset = app defaults)."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return True
    if stripped.startswith("#"):
        return True
    return stripped.startswith("$")


def _extra_env_valuefrom_empty(value_from: Any) -> bool:
    """True if an extraEnvVars valueFrom.secretKeyRef is missing or has unresolved ref fields."""
    if not isinstance(value_from, dict):
        return True
    secret_ref = value_from.get("secretKeyRef")
    if not isinstance(secret_ref, dict):
        return True
    return _extra_env_value_empty(secret_ref.get("name")) or _extra_env_value_empty(secret_ref.get("key"))


def _prune_empty_extra_env_vars(values_data: Dict[str, Any]) -> None:
    """Drop extraEnvVars with empty/unresolved value or valueFrom.secretKeyRef so optional settings stay app defaults."""
    extra = values_data.get("extraEnvVars")
    if not isinstance(extra, list):
        return
    values_data["extraEnvVars"] = [
        item
        for item in extra
        if isinstance(item, dict)
        and item.get("name")
        and (
            not _extra_env_value_empty(item.get("value"))
            or not _extra_env_valuefrom_empty(item.get("valueFrom"))
        )
    ]


def _finalize_optional_oidc_env(
    values_data: Dict[str, Any],
    variables: Dict[str, str],
    pipeline_data: Dict[str, Any],
) -> None:
    """
    When pipeline declares OAUTH_CLIENT_SECRET, strip OIDC extraEnvVars unless
    secret + Keycloak hostname + realm are all set; toggle ENABLE_OAUTH_SIGNUP.
    """
    if not _pipeline_declares_oidc(pipeline_data):
        return

    extra = values_data.get("extraEnvVars")
    if not isinstance(extra, list):
        return

    ready = _oidc_inputs_ready(variables)

    if not ready:
        extra = [
            item
            for item in extra
            if not (isinstance(item, dict) and _is_oidc_env_name(item.get("name") or ""))
        ]
        for item in extra:
            if isinstance(item, dict) and item.get("name") == "ENABLE_OAUTH_SIGNUP":
                item["value"] = "false"
        values_data["extraEnvVars"] = extra
        return

    for item in extra:
        if isinstance(item, dict) and item.get("name") == "ENABLE_OAUTH_SIGNUP":
            item["value"] = "true"

    extra = [
        item
        for item in extra
        if not (
            isinstance(item, dict)
            and _is_oidc_env_name(item.get("name") or "")
            and _oidc_env_value_invalid(item.get("value"))
        )
    ]
    values_data["extraEnvVars"] = extra


def _resolve_chart_path(component_dir: Path, pipeline_version: Optional[str]) -> Optional[Path]:
    """Pick chart-{version}.tgz from pipeline.yaml version, else newest chart-*.tgz."""
    version = (pipeline_version or "").strip()
    if version:
        candidate = component_dir / f"chart-{version}.tgz"
        if candidate.is_file():
            return candidate.resolve()
    charts = sorted(component_dir.glob("chart-*.tgz"), key=lambda p: p.name, reverse=True)
    if charts:
        return charts[0].resolve()
    return None


def _kubectl_get_pvc(
    namespace: str,
    pvc_name: str,
    cluster_api_url: str,
    cluster_token: str,
) -> Optional[Dict[str, str]]:
    """Return phase and storageClassName for a PVC, or None if missing."""
    env = os.environ.copy()
    env["KUBECONFIG"] = _create_kubeconfig(cluster_api_url, cluster_token)
    try:
        proc = subprocess.run(
            ["kubectl", "get", "pvc", pvc_name, "-n", namespace, "-o", "json"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        if proc.returncode != 0:
            return None
        obj = json.loads(proc.stdout or "{}")
        spec = obj.get("spec") or {}
        status = obj.get("status") or {}
        return {
            "phase": status.get("phase") or "",
            "storage_class_name": spec.get("storageClassName") or "",
        }
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return None


def _prune_empty_persistence_fields(pers: Dict[str, Any]) -> None:
    """Drop empty or unresolved placeholder persistence keys before Helm render."""
    for key in ("existingClaim", "storageClass"):
        val = pers.get(key)
        if val is None:
            continue
        if isinstance(val, str) and (not val.strip() or val.strip().startswith("$")):
            pers.pop(key, None)


def _apply_persistence_upgrade_hints(
    values_data: Dict[str, Any],
    variables: Dict[str, str],
    cluster_api_url: Optional[str],
    cluster_token: Optional[str],
    db: Optional[Session] = None,
) -> None:
    """
    On reinstall, reuse an existing bound PVC instead of patching immutable PVC fields.
    First install omits storageClass so the cluster default StorageClass is used.
    """
    pers = values_data.get("persistence")
    if not isinstance(pers, dict) or not pers.get("enabled"):
        return

    _prune_empty_persistence_fields(pers)

    explicit_claim = (variables.get("PERSISTENCE_EXISTING_CLAIM") or "").strip()
    if explicit_claim:
        pers["existingClaim"] = explicit_claim
        pers.pop("storageClass", None)
        return

    if not cluster_api_url or not cluster_token:
        _prune_empty_persistence_fields(pers)
        return

    release = (variables.get("RELEASE_NAME") or "").strip()
    namespace = (variables.get("NAMESPACE") or (get_default_namespace(db) if db is not None else "platform")).strip()
    if not release:
        _prune_empty_persistence_fields(pers)
        return

    info = _kubectl_get_pvc(namespace, release, cluster_api_url, cluster_token)
    if not info:
        _prune_empty_persistence_fields(pers)
        return

    phase = info.get("phase") or ""
    if phase not in ("Bound", "Pending"):
        _prune_empty_persistence_fields(pers)
        return

    # Reuse existing PVC; do not pass storageClass (chart skips PVC template when existingClaim is set).
    pers["existingClaim"] = release
    pers.pop("storageClass", None)
    _prune_empty_persistence_fields(pers)


def _create_values_file(
    component_dir: Path,
    variables: Dict[str, str],
    cluster_api_url: Optional[str] = None,
    cluster_token: Optional[str] = None,
    pipeline_data: Optional[Dict[str, Any]] = None,
    db: Optional[Session] = None,
) -> Optional[str]:
    """Materialize a temp values.yaml from variables.

    If `variables["values_yaml"]` is provided, that text is substituted and written.
    Otherwise `values.yaml` is parsed, variables merged, and persistence hints applied.
    """
    if pipeline_data is None:
        try:
            pipeline_data = parse_pipeline_yaml(component_dir)
        except Exception:
            pipeline_data = {}

    if "values_yaml" in variables:
        values_yaml_content = substitute_variables(variables["values_yaml"], variables)
        try:
            values_data = yaml.safe_load(values_yaml_content) or {}
        except yaml.YAMLError:
            values_data = None
        if isinstance(values_data, dict):
            _apply_persistence_upgrade_hints(
                values_data, variables, cluster_api_url, cluster_token, db=db
            )
            _finalize_optional_oidc_env(values_data, variables, pipeline_data)
            _prune_empty_extra_env_vars(values_data)
            fd, values_file = tempfile.mkstemp(suffix=".yaml", prefix="values-")
            try:
                with os.fdopen(fd, "w") as f:
                    yaml.dump(values_data, f, default_flow_style=False)
                return values_file
            except Exception:
                os.close(fd)
                return None
        fd, values_file = tempfile.mkstemp(suffix=".yaml", prefix="values-")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(values_yaml_content)
            return values_file
        except Exception:
            os.close(fd)
            return None

    values_data = parse_values_yaml(component_dir)
    if not values_data:
        return None

    values_data = substitute_variables_in_dict(values_data, variables)

    for key, value in variables.items():
        if key.isupper() and key not in ["CHART_PATH", "VALUES_FILE"]:
            continue
        if "." in key:
            _set_nested_value(values_data, key.split("."), value)

    _apply_persistence_upgrade_hints(
        values_data, variables, cluster_api_url, cluster_token, db=db
    )
    _prune_empty_host_aliases(values_data, variables)
    _finalize_optional_oidc_env(values_data, variables, pipeline_data)
    _prune_empty_extra_env_vars(values_data)

    fd, values_file = tempfile.mkstemp(suffix=".yaml", prefix="values-")
    try:
        with os.fdopen(fd, "w") as f:
            yaml.dump(values_data, f, default_flow_style=False)
        return values_file
    except Exception:
        os.close(fd)
        return None


def _set_nested_value(data: Dict, keys: List[str], value: Any):
    """Recursively set a nested dict value given a key path."""
    if len(keys) == 1:
        data[keys[0]] = value
    else:
        if keys[0] not in data:
            data[keys[0]] = {}
        _set_nested_value(data[keys[0]], keys[1:], value)
