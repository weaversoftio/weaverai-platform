"""Catalog scaffolding for agent-published apps (dev-mcp's project_create).

Structural copy of mcp_catalog.py's writer, scoped to Installation/apps/<category>/<name>/
(category default "custom") instead of Installation/apps/mcp/<name>/. Unlike mcp_catalog.py,
this module does NOT dispatch installs — deploys go through the existing generic
POST /api/components/{name}/install (CI calls it directly on every push, see dev-mcp's
CI template), so there is no app_catalog.dispatch_install/dispatch_uninstall here.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import yaml

from app.catalog_paths import get_catalog_root, get_generic_app_chart_path
from app.config import settings
from app.services.mcp_catalog import NAME_RE, validate_name, validate_semver  # reused, not duplicated

DEFAULT_CATEGORY = "custom"
DEFAULT_NAMESPACE = "apps"
DEFAULT_VERSION = "0.1.0"
# Matches apps_bundle_service.py/apps_bundle.py's own old_registry_prefix default —
# the registry host every catalog manifest assumes until an admin renames it
# (WEAVERAI_REGISTRY_HOST, default weaverai-registry.local).
DEFAULT_REGISTRY_HOST = settings.weaverai_registry_host


def validate_category(category: str) -> None:
    if not category or not NAME_RE.match(category):
        raise ValueError(f"invalid category: {category!r}; must match {NAME_RE.pattern}")


def _pipeline_yaml(name: str, version: str, hostname_default: str, image_repository_default: str) -> dict[str, Any]:
    """Shape matches mcp_catalog._pipeline_yaml: release_name/chart/values_file, not a values dict."""
    return {
        "description": f"Agent-published app: {name}",
        "app_name": name,
        "version": version,
        "has_ui": True,
        "vars": {
            "RELEASE_NAME": {"default": name, "required": True},
            "NAMESPACE": {"default": DEFAULT_NAMESPACE, "required": True},
            "HTTPROUTE_HOSTNAME": {"default": hostname_default, "required": True},
            "IMAGE_REPOSITORY": {"default": image_repository_default, "required": True},
            "IMAGE_TAG": {"default": "latest", "required": True},
        },
        "install": [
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
            {"task": "apply_yaml", "file": "httproute.yaml", "namespace": "$NAMESPACE"},
        ],
        "uninstall": [
            {"task": "apply_yaml", "file": "httproute.yaml", "namespace": "$NAMESPACE", "delete": True},
            {"task": "delete_release", "release_name": "$RELEASE_NAME", "namespace": "$NAMESPACE"},
        ],
    }


def _httproute_yaml(name: str, port: int) -> str:
    """Raw YAML text (not yaml.safe_dump'd) so the literal $HTTPROUTE_HOSTNAME token survives.
    Service name (backendRef) = release name = app name, since the chart's Service
    metadata.name is .Release.Name and RELEASE_NAME defaults to the app name.

    parentRefs explicitly names the Gateway's namespace ("platform") — required because
    this route lives in a different namespace (apps/$NAMESPACE) than the Gateway.
    Per the Gateway API spec, an unspecified parentRef namespace defaults to the HTTPRoute's
    OWN namespace, not the Gateway's; omitting this silently produces a route with no
    status/attachment at all (confirmed live: nginx-gateway-fabric never attaches it, no
    error surfaced anywhere). litellm's httproute.yaml (deploys into "inference", also
    cross-namespace from "platform") is the existing example of this exact pattern."""
    return f"""apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  labels:
    app: {name}
    component: {name}
    managed-by: weaverai-platform
  name: {name}-route
spec:
  hostnames:
  - $HTTPROUTE_HOSTNAME
  parentRefs:
  - group: gateway.networking.k8s.io
    kind: Gateway
    name: weaverai-gateway-fabric
    namespace: platform
  rules:
  - backendRefs:
    - group: ""
      kind: Service
      name: {name}
      port: {port}
      weight: 1
    matches:
    - path:
        type: PathPrefix
        value: /
"""


def write_catalog_entry(
    name: str,
    *,
    category: str = DEFAULT_CATEGORY,
    version: str = DEFAULT_VERSION,
    port: int = 8080,
    image_repository: str | None = None,
    hostname: str | None = None,
    registry_host: str | None = None,
) -> Path:
    """Write Installation/apps/<category>/<name>/{pipeline,values,httproute,category,chart-<version>.tgz}.

    Idempotent (mkdir(exist_ok=True), overwrites the generated files). Returns entry dir.

    Unlike mcp_catalog.py (which pre-sets $CHART_PATH itself before calling
    pipeline_execution_service directly), this deploys through the *generic*
    POST /api/components/{name}/install path, and task_executor._resolve_chart_path
    only auto-populates $CHART_PATH from a chart-<version>.tgz file physically
    present in the component's own directory — the same convention every other
    regular catalog component (gitea, n8n, ...) already follows. So a copy of the
    shared generic-app chart is placed here per entry rather than referenced in
    place; there's no per-entry template to diverge since it's a byte-for-byte copy.
    """
    validate_name(name)
    validate_category(category)
    validate_semver(version)

    root = get_catalog_root()
    entry_dir = root / category / name
    entry_dir.mkdir(parents=True, exist_ok=True)

    hostname_default = hostname or f"{name}.example.com"
    image_repository_default = image_repository or f"{registry_host or DEFAULT_REGISTRY_HOST}/apps/{name}"

    pipeline = _pipeline_yaml(name, version, hostname_default, image_repository_default)
    (entry_dir / "pipeline.yaml").write_text(yaml.safe_dump(pipeline, sort_keys=False))

    values = {
        "image": {"repository": "$IMAGE_REPOSITORY", "tag": "$IMAGE_TAG"},
        "port": port,
        "replicaCount": 1,
        "env": [],
        "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"cpu": "1000m", "memory": "1Gi"}},
    }
    (entry_dir / "values.yaml").write_text(yaml.safe_dump(values, sort_keys=False))
    (entry_dir / "httproute.yaml").write_text(_httproute_yaml(name, port))
    shutil.copyfile(get_generic_app_chart_path(), entry_dir / f"chart-{version}.tgz")

    if not (entry_dir / "category.yaml").exists():
        (entry_dir / "category.yaml").write_text(yaml.safe_dump({"category": category, "display_name": name}))

    # Category-root metadata (Installation/apps/<category>/category.yaml) — read by
    # component_service for the Services sidebar tab title. Seed once when the
    # category folder is new (e.g. "custom" doesn't pre-exist like "mcp"/"chat").
    # Title follows the category key so scaffolding into a non-default category
    # doesn't create a second sidebar section also labeled "Custom Apps".
    cat_root_meta = root / category / "category.yaml"
    if not cat_root_meta.exists():
        if category == DEFAULT_CATEGORY:
            title = "Custom Apps"
        else:
            title = " ".join(word.capitalize() for word in category.split("-"))
        cat_root_meta.write_text(yaml.safe_dump(
            {
                "title": title,
                "description": "Apps scaffolded and deployed by app-pilot-mcp.",
                "order": 900,
            },
            sort_keys=False,
        ))

    return entry_dir


def read_pipeline(name: str, category: str = DEFAULT_CATEGORY) -> dict[str, Any]:
    validate_name(name)
    validate_category(category)
    p = get_catalog_root() / category / name / "pipeline.yaml"
    if not p.exists():
        raise FileNotFoundError(f"no catalog entry: {category}/{name}")
    return yaml.safe_load(p.read_text()) or {}


def delete_catalog_entry(name: str, category: str = DEFAULT_CATEGORY) -> None:
    """Recursively remove the catalog directory. No-op if absent."""
    validate_name(name)
    validate_category(category)
    p = get_catalog_root() / category / name
    if p.exists():
        shutil.rmtree(p)
