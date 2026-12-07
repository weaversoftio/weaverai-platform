# Dev apps

A single scaffolding endpoint that writes the one-time catalog entry an
agent-published app needs before its first install. This exists to support
**dev-mcp** — a separate MCP server (deployed by `main.py`'s
`run_dev_mcp_bootstrap_once` bootstrap through the MCP Store, see
[mcp-integration.md](mcp-integration.md)) that gives a coding agent a Gitea
repo + CI pipeline for building small apps; its CI template calls this
endpoint's output straight into `POST /api/components/{name}/install`.

**Mounted at:** `/api/dev-apps`

**Feature flag:** `ENABLE_DEV_MCP` in `main.py` — true when either
`settings.enable_dev_mcp` or `settings.enable_dev_mcp_auto_install` is set
(the latter implies the former so the router that serves an
already-auto-installed dev-mcp instance doesn't itself 404).

## Code map

- Backend: `backend/app/api/dev_apps.py`, `backend/app/services/app_catalog.py`
- Frontend: none — called by dev-mcp's CI, not the WeaverAI UI.
- MCP tool: none in `mcp/src/waip_mcp/tools/` — this is consumed by the separate **dev-mcp** server/CI, not by waip-mcp.

## Key endpoints

| Method & path | Purpose |
|---|---|
| `POST /api/dev-apps/scaffold` | Write `pipeline.yaml`/`values.yaml`/`httproute.yaml`/`category.yaml` for a new agent-published app (`name`, `category` default `"custom"`, `port` default `8080`, optional `image_repository`/`hostname`) and return the resolved hostname + image repository |

## Notes

- `app_catalog.py` is a structural copy of `mcp_catalog.py`'s catalog writer,
  scoped to `Installation/apps/<category>/<name>/` instead of
  `Installation/apps/mcp/<name>/`. Unlike `mcp_catalog.py`, it does **not**
  dispatch installs itself — the generated pipeline is installed by CI calling
  the existing generic `POST /api/components/{name}/install`
  (see [components.md](components.md)), so there's no
  `app_catalog.dispatch_install`.
- The generated `pipeline.yaml` is a fixed shape: `ensure_namespace` →
  `apply_chart` (against a generic app chart resolved via
  `get_generic_app_chart_path()`) → `apply_yaml` for `httproute.yaml`, with
  `RELEASE_NAME`/`NAMESPACE`/`HTTPROUTE_HOSTNAME`/`IMAGE_REPOSITORY`/`IMAGE_TAG`
  as vars — this is what gives a freshly-scaffolded agent app a working
  install pipeline without any human writing YAML.
- `image_repository` defaults from the connected cluster's
  `default_image_registry` when not supplied.
- The router's own docstring is explicit that this is **admin-only**
  specifically because it's *not* added to `main.py`'s
  `viewer_allowed_prefixes` — see RBAC below.

## Services

- `app_catalog.py` — `write_catalog_entry()`, `read_pipeline()`; reuses `mcp_catalog.py`'s `NAME_RE`/`validate_name`/`validate_semver` rather than duplicating them.

## Auth / RBAC

`/api/dev-apps` has no per-route `require_viewer`/`require_admin` dependency
and is **not** in the middleware's `viewer_allowed_prefixes`, so it's
admin-only end to end via the middleware alone (a viewer's request never
reaches the handler).
