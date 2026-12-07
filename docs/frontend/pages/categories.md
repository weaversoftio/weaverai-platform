# Categories pages

**This is the single generic, catalog-driven frontend implementation that serves every category under `Installation/apps/<category>/`** — chat, code, automation, documentation, database, ui-monitoring, gateway, gpu-operator, sdlc, and any category added later. There is exactly one `CategoryOverview` / `CategoryUI` / `CategoryAppPage` implementation in the whole frontend; it is parameterized by the `:category` route segment and driven entirely by data — `category.yaml` (title/description, surfaced via `GET /api/catalog/categories`) and each component's `pipeline.yaml` (install vars, `has_ui`, etc., surfaced via the per-component variables endpoint). Adding a new category to the catalog on disk does **not** require any new frontend code or route — it only needs a `category.yaml` in `Installation/apps/<new-category>/` and it shows up automatically in the sidebar and at `/categories/<new-category>/...`.

The one deliberate exception is the `mcp` category, which swaps in a purpose-built sub-UI (`pages/Categories/Mcp/`) instead of the generic grid/iframe — see below.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/categories/:category/overview` | `CategoryOverview` | Grid of installed/available components for this category, filtered client-side from `getComponents()` by `component.category === :category` |
| `/categories/:category/:componentName` | v1 `CategoryUI` / v2 `AppInfoPage` | v1: fullscreen iframe; v2: app info card with **Open app** in a new tab |
| `/categories/:category/:componentName/app` | `CategoryAppPage` | **Pure redirect, no UI of its own**: `database`-category components → `/databases/:componentName/app`; every other category → `/services/:componentName/app` |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Categories/` (generic) + `frontend/src/pages/Categories/Mcp/` (mcp-specific: `McpCatalogList`, `McpEntryDetail`, `PublishMcpModal`, `RegistryBrowser`) |
| Backend router | `catalog.py` (`/api/catalog/categories` — category metadata) + `components.py` (`/api/components/*` — generic per-component data); `mcp` category instead hits `mcp.py`/`mcp_proxy.py` |
| MCP tool file | `mcp/src/waip_mcp/tools/components.py` (generic); no dedicated MCP-Store tool file observed — likely reached via the generated client |

## Key UI flows

- **One implementation, many categories**: `CategoryOverview`/`CategoryUI` read `:category` from the URL and do everything through `getComponentCategory(component) === category` filtering plus the generic `/api/components` endpoints — there is no per-category branch except the `mcp` special-case below.
- **The "app" route never renders its own page**: `CategoryAppPage` immediately decides, based on `isDatabaseCategory(category)`, whether to hand off to `DatabaseAppPage` or `ServiceAppPage` (see `pages/databases.md` / `pages/services.md`) — meaning all install/uninstall/logs/pods/files functionality for every catalog category is actually implemented in those two page families, not in `Categories/`.
- **`mcp` is special-cased twice**: `CategoryOverview` returns `<McpCatalogList/>` and `CategoryUI` returns `<McpEntryDetail name={componentName}/>` immediately when `category === 'mcp'`, bypassing the generic grid/iframe entirely. This is the "MCP Store" feature (browse/install/publish MCP servers, `PublishMcpModal`, `RegistryBrowser`) and it does not go through `CategoryAppPage`'s database/services redirect.
- **UI iframe pattern**: for non-mcp categories, `CategoryUI` follows the same `getComponentDeploymentInfo` → `getComponentVariables().has_ui` → `ensureComponentHttpRoute` → sandboxed `<iframe>` pattern as `ComponentUI`/`DatabaseUI`, and pushes the resolved URL into `UiLinkContext`.
- **Sidebar wiring**: `Sidebar.tsx` fetches `getCatalogCategories()` once and renders one collapsible nav section per category (with `ui-monitoring` pinned near the top), each linking to `/categories/:key/overview` plus one link per installed-with-UI component in that category — again, all from the same generic code path.

No feature-flag dependency.
