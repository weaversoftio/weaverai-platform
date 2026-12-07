# Catalog & installations

Two small routers that sit on top of the shared pipeline machinery: `catalog.py`
exposes category metadata for the UI's navigation, and `installations.py`
exposes installation status/cancel/SSE-stream for whatever component is
currently being installed (started via one of the component routers — see
[components.md](components.md)). The actual pipeline engine lives in
`pipeline_parser.py` and `pipeline_execution_service.py`.

**Mounted at:** `/api/catalog`, `/api/installations`

## Code map

- Backend: `backend/app/api/catalog.py`, `backend/app/api/installations.py`, `backend/app/services/pipeline_parser.py`, `backend/app/services/pipeline_execution_service.py`, `backend/app/services/task_executor.py`, `backend/app/services/installation_service.py`
- Frontend: `frontend/src/components/InstallModal`, `InstallProgress` (SSE consumer)
- MCP tool: `mcp/src/waip_mcp/tools/installations.py`

## Key endpoints

| Method & path | Purpose |
|---|---|
| `GET /api/catalog/categories` | Component category metadata (name/icon/etc. per category) for the sidebar/nav |
| `GET /api/installations/{name}/status` | Poll current installation state/progress/logs for a component |
| `POST /api/installations/{name}/cancel` | Cancel an in-progress install; optional `run_uninstall=true` also runs the uninstall pipeline for cleanup; recovers a "stuck" installing state if the background thread died |
| `GET /api/installations/{name}/stream` | Server-Sent Events stream of the same status (state/progress/logs), polled server-side every 0.5s until a terminal state |

## `pipeline.yaml` schema

Each catalog component directory (`Installation/apps/<category>/<component>/`)
has a `pipeline.yaml` parsed by `pipeline_parser.parse_pipeline_yaml()`:

- **`vars:`** — map of variable name → `{default, required, description, ...}`
  (or a bare string). Surfaced to the UI/API as the install form; merged with
  user-supplied overrides in `pipeline_execution_service._prepare_variables()`.
- **`derived_vars:`** (optional) — target variable → `{template, when_empty, requires}`;
  computed from other resolved variables via `$VAR` substitution when the
  target is empty and its `requires` are all non-empty.
- **`has_ui:`** (bool) — whether the component exposes a web UI (drives sidebar/iframe wiring).
- **`auto_install:`** (bool, default `true`) — `false` excludes a common-bs
  component from the startup bootstrap; it's still installable manually.
- **`gateway_response_headers:`** (optional) — `{remove: [...], set: [{name,value}], add: [...]}`
  HTTPRoute `ResponseHeaderModifier` overrides, validated by
  `pipeline_parser.get_gateway_response_headers_config()` and applied by
  `task_executor._apply_gateway_response_headers_to_httproute_yaml()` whenever
  `httproute.yaml` is applied.
- **`install:` / `uninstall:`** — ordered task lists. Each task has a `task:`
  type dispatched by `task_executor.execute_task()`: `ensure_namespace`,
  `apply_yaml` (with `$VAR` substitution, optional `delete: true`),
  `apply_chart` (helm upgrade --install against a `chart-<version>.tgz`, with
  stuck-release/PVC-immutability recovery baked in), `rollout`,
  `get_service_account_token`, `create_service_account`,
  `create_cluster_role_binding`, `delete_secret`, `delete_release`,
  `exec_command`, `keycloak_bootstrap`, `keycloak_register_client`.
  Install stops on first task failure; uninstall continues through failures
  so cleanup proceeds as far as possible.
- **`version:`** — selects `chart-<version>.tgz` in the component directory
  (falls back to the newest `chart-*.tgz` present).

`pipeline_execution_service.execute_pipeline_yaml()` is the entry point that
runs this whole install/uninstall block; `execute_yaml_file_rollout()` replays
just the `apply_yaml` task(s) for one file (used by the values-editor "rollout"
flow in [management.md](management.md) and the httproute-only reinstall
strategy).

**Note on naming:** `services/pipeline_executor.py` (singular "executor", no
`_service`) is a separate, older file that shells out to a per-component
`install.py`/`uninstall.py` script under a `backend/components/<name>/` path.
It is not imported anywhere in the current codebase — the pipeline engine
described above (`pipeline_execution_service.py`) is what actually runs. Don't
confuse the two when reading `services/`.

## SSE stream vs. status polling

Both `/status` and `/stream` read the same underlying state
(`installation_service.get_installation_status()`, backed by the
`InfrastructureComponent` row's `installation_state`/`installation_progress`/`installation_logs`
columns) — they're two transports over one source of truth, not two separate
tracking mechanisms:

- `/status` is a plain polled GET; the frontend can call it on an interval.
- `/stream` opens a long-lived `text/event-stream` response and does the
  polling server-side (every 0.5s), emitting `state`/`progress`/`logs`/`status`
  events only when a value changes, then a final `complete` event and closing
  the connection once the state reaches `completed`/`failed`/`cancelled`.

Use `/stream` for live progress UI; use `/status` for a one-off check or when
SSE isn't convenient (e.g. from a script/MCP tool).

## common-bs bootstrap-once behavior

`main.py`'s `run_common_bs_bootstrap_once()` startup hook (gated by
`ENABLE_COMMON_BS_AUTO_INSTALL`) calls
`common_bs_components.queue_auto_install_all_common_bs_components()` exactly
once per connected cluster, tracked by the `Cluster.common_bs_bootstrap_completed`
flag (so a restart doesn't re-queue installs). That function walks every
common-bs catalog component not already installed/installing, skips any with
`auto_install: false`, fills in default variables (and generates an HTTPRoute
hostname for `has_ui` components from the installed Gateway's pattern), then
starts installs — with one ordering rule: **garage** (object storage) is
started first and every other component is gated behind its
`garage-credentials` Secret appearing (polled up to ~10 minutes on a background
thread) before the rest are queued, since db-dumps/Velero/DCS all depend on
Garage being reachable. This bootstrap logic lives in
`common_bs_components.py` (not `installations.py`), reusing the same
`installation_service.start_installation()` entry point as a manual install.

## Auth / RBAC

`catalog.py` has no auth dependency of its own (viewer-readable via the global
middleware's `/api/catalog` prefix). `installations.py` uses
`require_viewer` for status/stream and `require_admin` for cancel.
