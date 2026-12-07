# Services pages

Lists and manages "common business services" — the `common-bs` catalog bundled under `Installation/core`/bootstrapped components (distinct from the per-category `Installation/apps/<category>` catalog served by the Categories pages). This is also where `ServiceAppPage` does double duty as the generic install/manage detail page for non-database components reached through Categories (see `docs/frontend/pages/categories.md`).

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/services/overview` | `ServicesOverview` | Grid of common-bs components (`getCommonBsComponents`) |
| `/services/:componentName` | `ComponentUI` | Fullscreen iframe to the component's own web UI, once installed |
| `/services/:componentName/app` | `ServiceAppPage` | Full detail page: install/uninstall/reinstall, pipeline variables, HTTPRoute selection, pod list + logs/describe/delete, installation logs, file browser + editor |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Services/` |
| Backend router | `common_bs_components.py` (`/api/common-bs/components/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/common_bs_extras.py` (+ generic `components.py`) |

Note: `pages/Services/Manage.tsx` also exists in this directory but is not referenced by any route in `App.tsx` — it's legacy code (still importing the `InstallProgress`/`LogsModal` components) that isn't reachable through the app today.

## Key UI flows

- **Overview → detail**: clicking a card in `ServicesOverview` navigates to `/services/:name/app`.
- **Install**: `ServiceAppPage` checks live status (`getCommonBsComponentStatus`); if not installed it opens `InstallConfirmModal` (catalog `common-bs`) to collect pipeline variables and pick a main UI HTTPRoute, then calls `installCommonBsComponent(...)` and does a full `window.location.reload()` on success — there's no SSE progress bar mounted in this flow today (the `subscribeToInstallation`/`InstallProgress` SSE machinery exists in `services/api/installations.ts` and the `InstallProgress` component but is currently only wired into the unrouted `Manage.tsx`).
- **Reinstall**: a separate "Reinstall" action calls the same install endpoint with `reinstall_upgrade: true` (helm upgrade --install in place, no uninstall step).
- **UI access**: `ComponentUI` (`/services/:name`) checks the component has pods and `has_ui`, then calls `ensureComponentHttpRoute`/`ensureServiceHttpRoute` to get an externally-reachable URL and renders it in a sandboxed `<iframe>`; the URL is also pushed into `UiLinkContext` so `Layout`/`Sidebar` can render it as a persistent link.
- **Files & images**: `ServiceAppPage` also embeds a directory browser (`getComponentFiles`/`getComponentFileContent`/`updateComponentFile`) and image scanning (`scanComponentImages`) — the same underlying calls used by the Management "Files"/"Images" tabs, scoped to this one component.

No feature-flag dependency.
