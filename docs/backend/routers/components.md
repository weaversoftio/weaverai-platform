# Components (generic / common-bs / gateway)

Three near-identical routers over the same underlying "catalog component"
concept, parameterized by directory (`component_type`): the **generic**
catalog (chat/code/automation/documentation/etc. apps a user installs
explicitly), **common-bs** (bootstrap infrastructure apps like Garage,
Velero, LiteLLM gateway, Keycloak — installed automatically at startup, see
[catalog-and-installations.md](catalog-and-installations.md)), and
**gateway** (the ingress/Gateway-Fabric-adjacent components). Databases are
the fourth catalog surface with the same shape but their own router — see
[databases.md](databases.md).

**Mounted at:** `/api/components`, `/api/common-bs/components`, `/api/gateway/components`

## Code map

- Backend: `backend/app/api/components.py`, `backend/app/api/common_bs_components.py`, `backend/app/api/gateway_components.py`, `backend/app/api/component_helpers.py` (shared handler bodies), `backend/app/services/component_service.py`, `backend/app/services/component_claim_service.py`, `backend/app/services/installation_service.py`
- Frontend: `frontend/src/pages/Apps/`, `frontend/src/pages/Categories/`, `frontend/src/pages/Services/`
- MCP tool: `mcp/src/waip_mcp/tools/components.py`, `mcp/src/waip_mcp/tools/common_bs_extras.py`

## Shared "catalog component" concept

All three routers point `component_service` at a different discovery/lookup
function per `component_type` (`"components"`, `"common-bs"`, `"gateway"`;
databases use `"databases-catalog"`), but call through the **same**
`component_helpers.py` handler bodies for every route below — the routers
themselves are thin wrappers wiring `discover_func`/`get_info_func`/`get_variables_func`
for their directory. Each type maps to a subdirectory under the catalog root
(`Installation/apps/<category>/...` for generic, plus dedicated common-bs/gateway
trees) resolved via `app/catalog_paths.py`; `component_service.resolve_component_dir()`
finds a specific component's directory given its name + type.

## Key endpoints (shape shared across all three routers)

| Method & path | Purpose |
|---|---|
| `GET /{prefix}` | List all components of this type from the catalog (not install status) |
| `GET /{prefix}/installed` | List only installed components |
| `GET /{prefix}/with-ui` (generic/databases) or `/with-httproute` (common-bs) | Installed components that have `has_ui: true` — sidebar entries |
| `GET /{prefix}/{name}/status` | DB + catalog-derived status for one component |
| `GET /{prefix}/{name}/variables` | `pipeline.yaml` vars + `values.yaml` + `has_ui`/`auto_install` for the install form |
| `GET /{prefix}/{name}/catalog-httproutes` | HTTPRoutes discovered in the component's catalog YAML (for "choose main UI route" during install) |
| `POST /{prefix}/{name}/install` | Start a background install (see [catalog-and-installations.md](catalog-and-installations.md) for the pipeline engine) |
| `POST /{prefix}/{name}/claim` | Mark an already-running (hand-deployed) helm release as installed, without re-running install |
| `POST /{prefix}/{name}/clear-installation-state` | Reset a stuck DB installation state without touching cluster resources |
| `POST /{prefix}/{name}/uninstall` | Run the uninstall pipeline |
| `GET /{prefix}/{name}/deployment` | Pod/deployment status for the component's namespace |
| `GET /{prefix}/{name}/installation-logs` | Combined install + uninstall logs |
| `GET/DELETE /{prefix}/{name}/pods/{pod}...` | Pod logs, describe, delete |
| `POST /{prefix}/{name}/restart` | Rolling restart of the component's deployments/statefulsets |
| `GET /api/components/{name}/history?limit=50` | **Admin-only** deploy history (install/upgrade/restart/uninstall; actor, role, via, image repo/tag, chart version), newest first. One generic route keyed by app name for every kind (component/common-bs/gateway/database/custom). Rows are `AppDeployEvent` (`app_deploy_events`), written by `services/app_history_service.record_event` (never raises); `/api/components` is on the viewer allow-list so the 403 for non-admins is enforced in the handler |
| `PUT /{prefix}/{name}/values` | Overwrite `values.yaml`; `auto_rollout=true` (default) triggers a background reinstall with the new values if the component is currently installed |
| `GET /{prefix}/{name}/logo` | Component logo asset |
| `GET /{prefix}/{name}/url`, `POST /{prefix}/{name}/ensure-httproute` | Resolve/read the component's HTTPRoute-backed UI URL |
| `GET /{prefix}/{name}/services` (common-bs/gateway only) | Kubernetes Services created by the component's Helm release |
| `PATCH /{prefix}/{name}/main-ui-route` (common-bs only) | Change which HTTPRoute powers the sidebar iframe post-install |
| `POST /{prefix}/{name}/httproute`, `POST /auto-create-httproutes` | **Removed** (410) — programmatic HTTPRoute creation; routes must come from pipeline YAML now |
| `POST /api/common-bs/components/auto-install-all` | Manually re-trigger the bootstrap-all-uninstalled-components flow (see [catalog-and-installations.md](catalog-and-installations.md)) |

## Notes

- `component_claim_service.py`'s "claim" verb: for a helm release that already
  exists in the cluster (deployed by hand or by earlier tooling) but has no
  matching `InfrastructureComponent` DB row (or one stuck short of
  `completed`), claim verifies the named release via helm-storage Secrets and
  flips the row to `installation_state="completed"` — a no-op if it's already
  there. It does not re-run `helm upgrade --install`.
- `components.py` (the generic router) does **not** attach
  `require_viewer`/`require_admin` dependencies to its routes at all — RBAC
  for it comes entirely from the global `authz_middleware` (viewer:
  GET/HEAD only, path under `/api/components`). `common_bs_components.py` and
  `gateway_components.py` layer explicit `require_viewer`/`require_admin`
  dependencies on top of the same middleware, so they enforce the same policy
  twice; behavior is equivalent either way.
- `values.yaml` edits with `auto_rollout=true` reuse
  `installation_service.start_installation(..., allow_reinstall=True)` — the
  same background-thread install path as a fresh install, just re-entrant.

## Services

- `component_service.py` — discovery (`discover_generic_components`, `discover_common_bs_components`, `discover_gateway_components`), status/variables lookup, `resolve_component_dir`.
- `component_claim_service.py` — the claim flow described above.
- `installation_service.py` — background install orchestration (locking, progress tracking); see [catalog-and-installations.md](catalog-and-installations.md).
- `httproute_service.py` — HTTPRoute/Gateway/Service discovery used by the URL/ensure-httproute/services endpoints.

## Auth / RBAC

`/api/components` is viewer-readable (GET) with no explicit route-level
gating (middleware only). `/api/common-bs/components` and
`/api/gateway/components` are viewer-readable (GET) and admin-gated for every
write (install/uninstall/restart/values/delete-pod/etc.), enforced both by
route-level `require_viewer`/`require_admin` and the global middleware.
