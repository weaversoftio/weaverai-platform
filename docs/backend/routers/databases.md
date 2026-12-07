# Databases

The fourth catalog surface alongside generic/common-bs/gateway components
(see [components.md](components.md) for the shared concept) — Postgres/Redis/etc.
database components from the `databases-catalog` directory, installed and
managed the same way as any other catalog component.

**Mounted at:** `/api/databases`

## Code map

- Backend: `backend/app/api/databases.py`, `backend/app/api/component_helpers.py` (shared handlers), `backend/app/services/component_service.py`
- Frontend: `frontend/src/pages/Databases/`
- MCP tool: no dedicated wrapper found in `mcp/src/waip_mcp/tools/`; `tools/_generated.py` (the auto-sync stub file for endpoints lacking a hand-written wrapper) is currently empty in this checkout, so databases isn't exposed to MCP agents as of this doc.

## Key endpoints

Same shape as the other three component routers (see
[components.md](components.md) for the full shared table); `component_type =
"databases-catalog"`:

| Method & path | Purpose |
|---|---|
| `GET /api/databases` | List all catalog databases |
| `GET /api/databases/installed` | Installed only |
| `GET /api/databases/with-ui` | Installed + `has_ui: true` (sidebar) |
| `GET /api/databases/{name}/status` \| `/variables` \| `/catalog-httproutes` | Status, install form variables, discovered HTTPRoutes |
| `POST /api/databases/{name}/install` \| `/claim` \| `/uninstall` | Install / claim-existing-release / uninstall |
| `POST /api/databases/{name}/clear-installation-state` | Reset a stuck DB row |
| `GET /api/databases/{name}/deployment` \| `/installation-logs` | Pod status, logs |
| `GET/DELETE /api/databases/{name}/pods/{pod}...` | Pod logs, describe, delete |
| `POST /api/databases/{name}/restart` | Rolling restart |
| `PUT /api/databases/{name}/values` | Overwrite `values.yaml`, optional auto-rollout |
| `GET /api/databases/{name}/logo` \| `/url` | Logo asset, HTTPRoute-backed UI URL |
| `POST /api/databases/{name}/ensure-httproute` | Read HTTPRoute hostname from cluster |

## Notes

- Installed databases with `has_ui: true` (e.g. a web admin console) surface
  the same way common-bs/gateway components do for the sidebar — `/with-ui`
  filters on both installed-in-cluster status and the `has_ui` pipeline flag.
- Logical dump/restore for databases (pg_dump-style portable exports, distinct
  from Velero volume snapshots) is a separate feature — see
  [backups.md](backups.md) (`api/database_dumps.py`), which discovers
  "dumpable" targets from among installed databases via `db_dump_service.list_dumpable()`.

## Services

- `component_service.py` — `discover_databases_catalog_components`, `get_databases_catalog_component_info`, `get_databases_catalog_component_variables`, `resolve_component_dir` (see [overview.md](../overview.md)).
- `installation_service.py` — background install/uninstall/reinstall orchestration.

## Auth / RBAC

Every route uses `require_viewer` (reads) or `require_admin` (writes)
explicitly, and `/api/databases` is in the middleware's
`viewer_allowed_prefixes`, so a viewer has full read access and no write
access — consistent with common-bs/gateway.
