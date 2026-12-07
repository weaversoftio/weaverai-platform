"""MCP Store catalog service: manifest validation, semver, pipeline.yaml writer."""
from __future__ import annotations

import re
import shutil
import yaml
from pathlib import Path
from typing import Any

from app.catalog_paths import get_mcp_catalog_root, get_mcp_chart_path
from app.config import settings
from app.services.ssrf_guard import UnsafeUpstreamUrlError, assert_public_http_url


KINDS = {"http", "stdio", "custom-built", "external"}
TRANSPORTS = {"http", "sse"}
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def validate_name(name: str) -> None:
    if not name or not NAME_RE.match(name):
        raise ValueError(f"invalid name: {name!r}; must match {NAME_RE.pattern}")


def validate_semver(version: str) -> None:
    if not SEMVER_RE.match(version or ""):
        raise ValueError(f"invalid semver: {version!r}")


def _semver_tuple(v: str) -> tuple[int, int, int]:
    a, b, c = v.split(".")
    return int(a), int(b), int(c)


def highest_semver(versions: list[str]) -> str:
    if not versions:
        raise ValueError("no versions")
    return max(versions, key=_semver_tuple)


def validate_manifest(m: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalise an MCP manifest. Returns normalised dict."""
    kind = m.get("kind")
    transport = m.get("transport")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    if transport not in TRANSPORTS:
        raise ValueError(f"transport must be one of {sorted(TRANSPORTS)}")

    out: dict[str, Any] = {"kind": kind, "transport": transport}

    if kind in ("http", "stdio"):
        if not m.get("image"):
            raise ValueError("image required for kind=http|stdio")
        out["image"] = m["image"]
        if kind == "stdio":
            cmd = m.get("command")
            if not isinstance(cmd, list) or not cmd:
                raise ValueError("command (list[str]) required for kind=stdio")
            out["command"] = cmd
    elif kind == "custom-built":
        if m.get("source_ref"):
            out["source_ref"] = m["source_ref"]
    elif kind == "external":
        url = m.get("upstream_url")
        if not url or not url.startswith(("http://", "https://")):
            raise ValueError("upstream_url (http(s)://...) required for kind=external")
        try:
            assert_public_http_url(url)
        except UnsafeUpstreamUrlError as e:
            raise ValueError(str(e)) from e
        out["upstream_url"] = url
        if m.get("upstream_auth"):
            ua = m["upstream_auth"]
            if not ua.get("secret_ref"):
                raise ValueError("upstream_auth.secret_ref required when upstream_auth set")
            out["upstream_auth"] = {
                "secret_ref": ua["secret_ref"],
                "header": ua.get("header", "Authorization"),
            }

    out["tools_introspect"] = bool(m.get("tools_introspect", True))
    out["tags"] = list(m.get("tags") or [])
    out["public"] = bool(m.get("public", False))
    out["allowed_roles"] = list(m.get("allowed_roles") or [])
    out["audit"] = bool(m.get("audit", True))
    out["env"] = list(m.get("env") or [])
    # Opt-in only: the shared chart deploys arbitrary third-party images, so
    # granting Kubernetes API access by default would hand every install
    # cluster-admin. Servers that are themselves a Kubernetes control-plane
    # client (e.g. kubernetes-mcp-server) must declare this explicitly.
    out["cluster_access"] = bool(m.get("cluster_access", False))
    return out


MCP_NAMESPACE = "mcps"


def _pipeline_yaml(name: str, version: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """Render the catalog pipeline.yaml for an MCP entry.

    Shape must match what `pipeline_execution_service.execute_pipeline_yaml` /
    `task_executor` actually consume (release_name/chart/values_file, not the
    release/values-dict shape this used to emit).
    """
    kind = manifest["kind"]
    install_steps: list[dict[str, Any]] = []
    uninstall_steps: list[dict[str, Any]] = []
    if kind in ("http", "stdio", "custom-built"):
        install_steps = [
            {"task": "ensure_namespace", "namespace": "$NAMESPACE"},
            {
                "task": "apply_chart",
                "release_name": "$RELEASE_NAME",
                "chart": "$CHART_PATH",
                "namespace": "$NAMESPACE",
                "values_file": "$VALUES_FILE",
                "wait": True,
                "timeout": "5m",
            },
        ]
        uninstall_steps = [
            {
                "task": "delete_release",
                "release_name": "$RELEASE_NAME",
                "namespace": "$NAMESPACE",
            },
        ]
    return {
        "description": f"MCP Store entry: {name}",
        "app_name": name,
        "version": version,
        "has_ui": False,
        "mcp": manifest,
        "vars": {
            "RELEASE_NAME": {"default": name, "required": True},
            # Declared here (not just passed at call time) so the generic
            # "is it installed" Helm-secret lookup (which reads this default)
            # checks the right namespace instead of falling back to "platform".
            "NAMESPACE": {"default": MCP_NAMESPACE, "required": True},
            "REGISTRY_NODE_IP": {
                "default": "",
                "required": False,
                "description": "Node IP for the platform registry hostAlias "
                "(auto-filled from the cluster when empty; see install-zot.sh)",
            },
        },
        "install": install_steps,
        "uninstall": uninstall_steps,
    }


def write_catalog_entry(name: str, version: str, manifest: dict[str, Any]) -> Path:
    """Write Installation/apps/mcp/<name>/{pipeline,values,category}.yaml. Returns entry dir."""
    validate_name(name)
    validate_semver(version)
    manifest = validate_manifest(manifest)

    root = get_mcp_catalog_root()
    entry_dir = root / name
    entry_dir.mkdir(parents=True, exist_ok=True)

    (entry_dir / "pipeline.yaml").write_text(
        yaml.safe_dump(_pipeline_yaml(name, version, manifest), sort_keys=False)
    )
    values: dict[str, Any] = {
        "image": manifest.get("image", ""),
        "transport": manifest["transport"],
        "command": manifest.get("command", []),
        "port": 8080,
        # "admin" level is intentionally not settable via this API — see
        # mcp-server-chart/values.yaml. The publish API can only ever request
        # the scoped read-only role.
        "clusterAccess": {"enabled": bool(manifest.get("cluster_access", False)), "level": "readonly"},
        "env": manifest.get("env", []),
        # The platform registry host (WEAVERAI_REGISTRY_HOST) only resolves via a node-level /etc/hosts entry
        # (install-zot.sh), invisible to this pod's own DNS — same gap act-runner.yaml
        # works around. Pruned by _prune_empty_host_aliases when REGISTRY_NODE_IP
        # can't be auto-filled (e.g. REGISTRY_MODE=internet/your_registry).
        "hostAliases": [{"ip": "$REGISTRY_NODE_IP", "hostnames": [settings.weaverai_registry_host]}],
    }
    (entry_dir / "values.yaml").write_text(yaml.safe_dump(values, sort_keys=False))
    if not (entry_dir / "category.yaml").exists():
        (entry_dir / "category.yaml").write_text(
            yaml.safe_dump({"category": "mcp", "display_name": name})
        )
    return entry_dir


def _connected_cluster(db: Any) -> Any:
    from app import models

    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
    if not cluster:
        raise RuntimeError("no connected cluster")
    return cluster


def dispatch_install(db: Any, name: str, version: str, manifest: dict[str, Any]) -> tuple[str | None, str]:
    """Run the catalog install for an MCP entry.

    Returns (service_url, status). For kind=external returns (None, 'ready').
    For image-kind entries, runs the real pipeline runner (pipeline_execution_service,
    the same one every other catalog component uses) against the connected cluster
    and returns (service_url, 'ready') on success. Raises RuntimeError on failure —
    callers running this off the request path must catch it and mark the install failed.
    """
    if manifest["kind"] == "external":
        return None, "ready"

    from app.services import pipeline_execution_service

    cluster = _connected_cluster(db)
    ok, logs, _ = pipeline_execution_service.execute_pipeline_yaml(
        component_name=name,
        pipeline_type="install",
        cluster_api_url=cluster.api_url,
        cluster_token=cluster.token,
        variables={
            "CHART_PATH": str(get_mcp_chart_path()),
            "RELEASE_NAME": name,
            "NAMESPACE": MCP_NAMESPACE,
        },
        component_type="mcp",
        db=db,
    )
    if not ok:
        raise RuntimeError(logs)
    return f"http://{name}.{MCP_NAMESPACE}.svc:8080", "ready"


def dispatch_uninstall(db: Any, name: str, manifest: dict[str, Any]) -> None:
    """Tear down the Helm release for an image-kind MCP entry. No-op for external."""
    if manifest.get("kind") == "external":
        return

    from app.services import pipeline_execution_service

    cluster = _connected_cluster(db)
    ok, logs, _ = pipeline_execution_service.execute_pipeline_yaml(
        component_name=name,
        pipeline_type="uninstall",
        cluster_api_url=cluster.api_url,
        cluster_token=cluster.token,
        variables={"RELEASE_NAME": name, "NAMESPACE": MCP_NAMESPACE},
        component_type="mcp",
        db=db,
    )
    if not ok:
        raise RuntimeError(logs)


def delete_catalog_entry(name: str) -> None:
    """Recursively remove the catalog directory for an MCP entry. No-op if absent."""
    p = get_mcp_catalog_root() / name
    if p.exists():
        shutil.rmtree(p)


def read_manifest(name: str) -> dict[str, Any]:
    """Load the `mcp:` block from a catalog entry's pipeline.yaml."""
    p = get_mcp_catalog_root() / name / "pipeline.yaml"
    if not p.exists():
        raise FileNotFoundError(f"no catalog entry: {name}")
    data = yaml.safe_load(p.read_text()) or {}
    return data.get("mcp") or {}
