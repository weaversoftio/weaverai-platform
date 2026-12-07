# AppPilot (`/api/apppilot`)

Scoped lifecycle API for **custom catalog apps** under
`Installation/apps/custom/<name>/`. Consumed by the AppPilot MCP Store entry
(`Installation/apps/sdlc/apppilot/` + `Installation/apps/mcp/apppilot/`), not
by the generic Components UI.

**Feature flag:** `APPPILOT_FLAG` / `settings.apppilot_flag` (default off).
When off the
router is not registered (404).

**Roles:** `admin` or service-token role `apppilot`. The `apppilot` role is
allowlisted in `authz_middleware` to `/api/apppilot` only (deny-by-default for
any other role name).

## Code map

| Concern | File |
|---|---|
| Router | `backend/app/api/apppilot.py` |
| Catalog scaffold/delete | `backend/app/services/app_catalog.py` |
| Install/uninstall helpers | `backend/app/api/component_helpers.py` |
| MCP server | `Installation/apps/sdlc/apppilot/` |
| MCP Store packaging | `Installation/apps/mcp/apppilot/` |

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/api/apppilot/apps` | List `custom/*` apps + install state |
| POST | `/api/apppilot/apps/{name}/scaffold` | Write catalog entry; category fixed to `custom` |
| POST | `/api/apppilot/apps/{name}/clear-installation-state` | Unstick prior install |
| POST | `/api/apppilot/apps/{name}/install` | Install/upgrade via `install_component_helper` |
| GET | `/api/apppilot/apps/{name}/installation-status` | Same payload as `/api/installations/{name}/status` |
| GET | `/api/apppilot/apps/{name}/installation-logs` | Pipeline logs |
| POST | `/api/apppilot/apps/{name}/uninstall` | Uninstall pipeline |
| DELETE | `/api/apppilot/apps/{name}` | Uninstall (best-effort) + delete catalog dir |
| GET | `/api/apppilot/apps/{name}/status` | Component status snapshot |
| GET | `/api/apppilot/apps/{name}/logs` | First pod logs in namespace `apps` |

## Install variable hardening

Caller may only supply `IMAGE_TAG`, `IMAGE_REPOSITORY`, `HTTPROUTE_HOSTNAME`.
`NAMESPACE` is always forced to `apps`. Extra keys → 400.
`IMAGE_REPOSITORY`, when present, must start with
`{cluster.default_image_registry}/apps/` (fallback host
`weaverai-registry.local`).

## Related

- [`dev-apps.md`](dev-apps.md) — broader scaffold API used by `dev-mcp` (admin token)
- [`docs/catalog/apppilot.md`](../../catalog/apppilot.md) — client UX + install runbook (`app-pilot`)
- [`docs/architecture/auth-and-rbac.md`](../../architecture/auth-and-rbac.md) — `apppilot` role
