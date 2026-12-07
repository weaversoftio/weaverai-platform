# Component Catalog (`Installation/apps/`, `Installation/core/`)

The catalog is the YAML-pipeline-driven Helm chart library that backs the
platform's install UI (and the MCP `components_install` tool). Every
installable thing — chat apps, databases, gateways, GPU support, MCP Store
entries — is a directory under `Installation/apps/<category>/<component>/`
containing a `pipeline.yaml` that declares its install/uninstall steps and a
packaged Helm chart or raw manifests to apply.

This page covers the schema and the end-to-end install flow. Each category
has its own page with a component table and cross-references; see the table
at the bottom.

## Path layout convention

```
Installation/
  apps/
    <category>/
      category.yaml            # optional: title, description, sidebar order
      <component>/
        pipeline.yaml           # required: vars + install/uninstall steps
        values.yaml              # (or values-*.yaml) Helm values passed to apply_chart
        chart-X.Y.Z.tgz          # packaged Helm chart (or a manifest-only component)
        httproute.yaml           # optional: Gateway HTTPRoute manifest
        README.md                # optional: component-specific notes
  core/
    <bundle>/                    # gateway, keycloak, lvmlocalpv, mayastore, metalb,
                                  # registry, weaverai — infra bootstrap, not category components
```

Not every top-level directory under `Installation/apps/` is a selectable
"category" in the UI. The backend (`component_service.py`,
`CATALOG_NON_CATEGORY_TOP_LEVEL`) excludes `gateway`, `gpu-operator`,
`_shared`, and `skills` from the generic category list — `gateway` and
`gpu-operator` are handled by their own dedicated routers/UI surfaces instead
of the generic component-category flow, and `_shared`/`skills` hold
catalog-wide assets (shared charts, the Agent Skills store) with no
`category.yaml` of their own. Everything else under `apps/` (including
`sdlc`) is treated as a normal
category and gets a default title derived from its directory name if
`category.yaml` is absent.

## `category.yaml` schema

Optional, one per category directory. All fields are optional; if the file
is missing, the backend falls back to a title derived from the directory
name and a generic description.

```yaml
title: Database
description: Manage database and data platform components.
order: 6
```

- `title` — display name in the sidebar/UI.
- `description` — one-line category description.
- `order` — sidebar sort order (lower first).

## `pipeline.yaml` schema

Real example, trimmed from `Installation/apps/chat/open-webui/pipeline.yaml`:

```yaml
description: "Open WebUI is an extensible, feature-rich, and user-friendly self-hosted WebUI..."
app_name: "Open WebUI"
version: "14.6.0"
has_ui: true

vars:
  RELEASE_NAME:
    description: "Helm release name for Open WebUI"
    default: "open-webui"
    required: true
  NAMESPACE:
    description: "Kubernetes namespace where Open WebUI will be installed"
    default: "platform"
    required: true
  HTTPROUTE_HOSTNAME:
    description: "Public hostname for Open WebUI (Gateway HTTPRoute); auto-generated from Gateway when UI install runs"
    default: "open-webui.example.com"
    required: true
  # ... more vars (secrets, optional OIDC fields, etc.)

install:
  - task: ensure_namespace
    namespace: $NAMESPACE

  - task: apply_chart
    release_name: $RELEASE_NAME
    chart: $CHART_PATH
    namespace: $NAMESPACE
    values_file: $VALUES_FILE
    wait: true
    timeout: 15m

  - task: rollout
    statefulset: $RELEASE_NAME
    namespace: $NAMESPACE
    timeout: 600s

  - task: apply_yaml
    file: "httproute.yaml"
    namespace: $NAMESPACE

uninstall:
  - task: apply_yaml
    file: "httproute.yaml"
    namespace: $NAMESPACE
    delete: true
  - task: delete_release
    release_name: $RELEASE_NAME
    namespace: $NAMESPACE
```

Top-level keys:

| Key | Purpose |
|-----|---------|
| `description` | Long-form description shown in the install dialog. |
| `app_name` | Display name. |
| `version` | Chart/app version shown in the UI. |
| `has_ui` | Whether the component exposes a web UI (drives "Open" links; some components, e.g. Velero, omit or set this `false`). |
| `auto_install` | Set `false` to exclude a component from the common-bs automatic bootstrap (e.g. `documentation/dcs`, whose images live in a private registry not present in internet-mode installs). |
| `vars` | Map of `NAME: {description, default, required}` — the form fields the UI (and MCP `components_install`) surface. `$VAR` references in `install`/`uninstall` steps are substituted from these (plus computed vars like `$CHART_PATH`/`$VALUES_FILE`). |
| `install` | Ordered list of steps, each a `task:` type plus task-specific fields. |
| `uninstall` | Mirror list run on removal. |

Step (`task:`) types implemented by `task_executor.execute_task`:

`ensure_namespace`, `apply_chart`, `apply_yaml` (manifest apply; `delete: true` reverses it), `rollout` (wait for a Deployment/StatefulSet), `exec_command` (arbitrary shell, e.g. `kubectl set env` for OIDC wiring), `delete_release`, `delete_secret`, `create_kubeconfig_secret`, `get_service_account_token`, `create_service_account`, `create_cluster_role_binding`, `keycloak_bootstrap`, `keycloak_register_client`.

## `WEAVERAI_CATALOG_ROOT` resolution

`backend/app/catalog_paths.py` (`get_catalog_root`) resolves the filesystem
root containing `chat/`, `code/`, `gateway/`, `gpu-operator/`, etc., in this
order:

1. `WEAVERAI_CATALOG_ROOT` env var, if set (directory created if missing).
2. `<repo>/Installation/apps` — local git checkout.
3. `<backend>/Installation/apps` — e.g. Docker Compose bind-mount.
4. `/app/data/weaverai-catalog` — slim production image + PVC subpath fallback.

Related helpers on the same module: `get_mcp_catalog_root()` (`<catalog>/mcp`),
`get_skills_catalog_root()` (`<catalog>/skills`, the writable Agent Skills
store), `get_skills_seed_root()` (`<catalog>/_shared/skills`, the read-only
bundled seed skills), `get_mcp_chart_path()` / `get_generic_app_chart_path()`
(resolve the newest packaged `.tgz` under `_shared/mcp-server-chart/` and
`_shared/generic-app-chart/` respectively — see
[shared-templates.md](shared-templates.md)).

## End-to-end install flow

1. **Trigger** — the frontend install form, or the MCP server's
   `components_install` tool, posts the component name + resolved `vars` to
   the backend.
2. **Validate** — the backend loads `pipeline.yaml`, checks required vars are
   present, and resolves `$CHART_PATH`/`$VALUES_FILE` and other substitutions
   (`pipeline_parser.py`).
3. **Execute** — `pipeline_executor` runs the `install:` steps in order;
   each step is dispatched to `task_executor.execute_task`, which shells out
   to `helm`, `kubectl`, or `skopeo` (`kubectl_runner.py`) as appropriate.
4. **Observe progress** — the frontend either opens an SSE stream at
   `/api/installations/{name}/stream` or polls `/api/installations/{name}/status`;
   both reflect the same underlying installation state (running step,
   success/failure, logs).
5. **Uninstall** mirrors the same mechanism against the `uninstall:` steps.

## Categories

| Category | Directory | Purpose | Docs |
|---|---|---|---|
| UI & Monitor | `apps/ui-monitoring/` | Kubernetes dashboards, LLM observability, and a registry UI proxy. | [ui-monitoring.md](ui-monitoring.md) |
| Chat | `apps/chat/` | Self-hosted chat/LLM web UI, terminals, and WeaverAI Memory Fabric. | [chat.md](chat.md) |
| Code | `apps/code/` | In-browser coding workspace and git hosting. | [code.md](code.md) |
| Automation | `apps/automation/` | Workflow automation and low-code LLM app builders. | [automation.md](automation.md) |
| Database | `apps/database/` | Databases, vector stores, object storage, and backup/restore. | [database.md](database.md) |
| Gateway | `apps/gateway/` | AI model routing gateway (excluded from the generic category list; has its own backend router). | [gateway.md](gateway.md) |
| Documentation | `apps/documentation/` | Document compliance/management suite. | [documentation.md](documentation.md) |
| Security | `apps/security/` | Cluster security scanning and posture auditing (CVE image scanning via `trivy-operator`). | [security.md](security.md) |
| SDLC | `apps/sdlc/` | NYXUS / OpenShell sandboxes and developer MCP tooling (dev-mcp, AppPilot). | [sdlc.md](sdlc.md) |
| MCP Store | `apps/mcp/` | Model Context Protocol servers published/installed via the platform. | [mcp-store.md](mcp-store.md) |
| GPU Operator | `apps/gpu-operator/` | NVIDIA GPU Operator for inference nodes (excluded from the generic category list; standalone). | [gpu-operator.md](gpu-operator.md) |
| _shared | `apps/_shared/` | Catalog-wide assets: shared Helm charts for agent-published apps and MCP Store entries, plus bundled seed Agent Skills. | [shared-templates.md](shared-templates.md) |
| Core bundles | `Installation/core/` | Cluster infra bootstrap (Gateway, Keycloak, storage, MetalLB, registry, the WeaverAI platform chart itself) — installed once via `install.sh`, not through the component-category pipeline. | [core-bundles.md](core-bundles.md) |
