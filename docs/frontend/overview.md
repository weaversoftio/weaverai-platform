# Frontend overview

React 18 + TypeScript app in `frontend/src/`, built with Vite and React Router 6. Entry point is `frontend/src/index.tsx`, which mounts `frontend/src/App.tsx`. Dev/build commands (`npm install`, `npm run dev`, `npm run build`) are defined in `frontend/package.json`.

`App.tsx` bootstraps by fetching `GET /api/auth/config` and `GET /api/config` before rendering anything, then nests providers: `ThemeProvider` → `AuthProvider` → `FeaturesProvider` → `ConfirmProvider` → `Router`. Everything except `/auth/callback`, `/auth/silent-callback` and `/login` renders inside `ProtectedRoute` (auth gate) → `Layout` (sidebar + top bar + `<Outlet/>`).

## Routing table

Source of truth: `frontend/src/App.tsx`. All paths below are relative to `/` and render inside `Layout`, except the two `/auth/*` callback routes, which render standalone (outside `Layout`, before the auth gate — they need to run while the OIDC handshake is still in flight), and `/login`, which wraps `ProtectedRoute` itself and is outside `Layout`.

| Path | Element | Notes |
|---|---|---|
| `/login` | `LoginRoute` | `ProtectedRoute` wrapper that sends signed-in users to the app; shows the login form / Keycloak redirect otherwise |
| `/auth/callback` | `AuthCallback` | OIDC redirect landing page (outside `ProtectedRoute`) |
| `/auth/silent-callback` | `SilentCallback` | OIDC silent-renew iframe target (outside `ProtectedRoute`) |
| `/` (inside `App`) | redirect → `/cluster/overview` | v1 router entry point |
| `/cluster/overview` | `ClusterOverview` | |
| `/cluster/management` | `ClusterManagement` | also embedded read-only inside Management's "Cluster" tab |
| `/services/overview` | `ServicesOverview` | common-bs catalog list |
| `/services/:componentName` | `ComponentUI` | fullscreen iframe to the component's UI |
| `/services/:componentName/app` | `ServiceAppPage` | install/uninstall/logs/pods/files detail page |
| `/databases/overview` | `DatabasesOverview` | databases catalog list |
| `/databases/:componentName` | `DatabaseUI` | fullscreen iframe |
| `/databases/:componentName/app` | `DatabaseAppPage` | detail page, adds Dump/Restore |
| `/categories/:category/overview` | `CategoryOverview` | generic catalog-driven overview (see `pages/categories.md`); `category === 'mcp'` renders `McpCatalogList` instead |
| `/categories/:category/:componentName` | v1 `CategoryUI` / v2 `AppInfoPage` | v1: fullscreen iframe; v2: app info card + Open app (new tab). `category === 'mcp'` renders `McpEntryDetail` |
| `/categories/:category/:componentName/app` | `CategoryAppPage` | pure redirect: database-category components → `/databases/:name/app`, everything else → `/services/:name/app` |
| `/inference/overview` | `InferenceOverview` | GPU Operator + Gateway status/install |
| `/inference/monitoring` | `InferenceMonitoring` | serving cards with Now / 6h–7d / Custom look-back, 24h headline when traffic exists — see [pages/monitoring.md](pages/monitoring.md) |
| `/inference/models` | `InferenceModels` | inference deployments list + gallery import operations (cancel / retry / dismiss). `/inference/activity` redirects here. |
| `/inference/models/:name/logs` | `DeploymentLogsPage` | full-page logs (follow, filter, copy, download) — registered before the `inference/:componentName` catch-all |
| `/inference/models/deploy` | `InferenceDeployModelPage` | wraps `DeployModelModal` in `embedded` mode |
| `/inference/model-gallery` | `ModelGalleryPage` | staged weights, verification badges, disk capacity |
| `/inference/model-gallery/upload` | `GalleryUploadPage` | archive contract + verified upload |
| `/inference/model-gallery/deploy` | `GalleryDeployPage` | profile + physical GPU pinning, Advanced for raw resources |
| `/inference/upload-model` | `InferenceUploadModelPage` | direct-to-S3 model upload (presign/multipart, progress, abort) + import job list; deep-links into `DeployModelModal` on success |
| `/inference/huggingface` | `InferenceHuggingFacePage` | HF download jobs |
| `/inference/gpu-operator` | `InferenceGpuOperator` | GPU Operator detail/status |
| `/inference/:componentName` | `GatewayUI` | fullscreen iframe to a gateway component (e.g. LiteLLM) |
| `/apps/overview` | `AppsOverview` | feature-flagged (`appsSectionEnabled`); admins get `AppsBundleForm` (preview/apply an Apps Bundle), viewers get a read-only notice — same underlying UI Management's "Apps bundle" tab embeds (see `pages/apps.md`) |
| `/apps/manage` | redirect → `/apps/overview` | legacy path |
| `/skills` | redirect → `/skills/installed` | feature-flagged, see below |
| `/skills/installed/:skillName` | `SkillDetail` | kept as a top-level route (not nested under `/categories`) so `Layout`'s fullscreen-iframe treatment for two-segment `/categories/*` paths doesn't swallow it |
| `/skills/:tab` | `SkillsPage` | tab is one of `installed` / `marketplace` / `sources` |
| `/backups/*` | redirect → `/management` | legacy path; the Backups tab now lives inside Management |
| `/management` | `ManagementPage` | sub-tabbed (see `pages/management.md`) |
| `/assistant/settings` | `AssistantSettingsPage` | feature-flagged (`assistantEnabled`), admin-only; see [`pages/assistant.md`](pages/assistant.md) |
| `/release-notes` | `ReleaseNotesPage` | |

Translations (English/Hebrew, RTL) are described in [i18n.md](i18n.md).

## Feature flags (`FeaturesContext`)

`frontend/src/contexts/FeaturesContext.tsx` wraps the `GET /api/config` response (`AppConfig`) fetched once in `App.tsx`, and exposes `useFeatures()`:

- `backupEnabled` (from `backup_enabled`) — gates the Backups (unified app backups + database dumps) / App Configs tabs inside Management.
- `skillsEnabled` (from `skills_enabled`) — gates the entire Skills sidebar section and its routes.
- `skillsMarketplaceEnabled` (from `skills_marketplace_enabled`) — gates the Marketplace tab within Skills; the backend already ANDs this with `skills_enabled`.
- `assistantEnabled` (from `assistant_enabled`) — gates the Platform Assistant widget/bubble and `/assistant/settings`; `AssistantContext` further ANDs this with `isAdmin` client-side. See [`pages/assistant.md`](pages/assistant.md).
- `appsSectionEnabled` (from `apps_section_flag`) — gates `/apps/overview` (redirects to `/cluster/overview` when off).
- `sidebarCollapseEnabled` (from `sidebar_collapse_flag`) — no longer read: the sidebar's icon-only rail toggle is always available in both UIs (state persisted via `utils/sidebarPrefs`).
- `globalSearchEnabled` (from `global_search_flag`) — enables the `GlobalSearchOverlay` (Cmd/Ctrl-K style catalog/page search), both provided by `GlobalSearchContext`.
- `contextualHelpEnabled` (from `contextual_help_flag`) — gates in-page contextual help affordances.
- `platformVersion` (from `platform_version`) — shown in the top bar / release notes.

`backup_enabled`/`skills_enabled`/`assistant_enabled` mirror the `BACKUP_FLAG`/`SKILLS_FLAG`/`ASSISTANT_FLAG` backend env vars; the four UX flags above are frontend-only with no backend env wiring — see [feature-flags.md](../architecture/feature-flags.md) for the full table.

## Shared component inventory (`frontend/src/components/`)

| Component | One-liner |
|---|---|
| `Layout` (+ `Sidebar`, `TopBar`, `UserMenu`, `UiLinkContext`) | App shell: collapsible sidebar nav (built from `/api/catalog/categories` + auth/feature state), top bar (language switcher, attention bell and an initials avatar whose menu holds theme, V1/V2 switch, what's new, Send feedback (opens `FeedbackDialog`, see `backend/routers/feedback.md`), Management and log out), and the `<Outlet/>`; also special-cases certain two-segment `/categories/*` and inference/gateway paths into a fullscreen iframe shell |
| `InstallModal` | Standalone install form (pipeline vars + `values.yaml` editor) against `/api/common-bs/components`; currently only self-referenced (its CSS is reused by `InstallConfirmModal`) — not wired into any routed page today |
| `InstallConfirmModal` | The install form actually used by `ServiceAppPage`, `DatabaseAppPage`, and `Inference/Overview` — loads pipeline vars + HTTPRoute choices for whichever catalog (`common-bs`/`databases`/`gateway`/`components`) is passed in, confirms, then calls the catalog's install endpoint directly (no SSE mount today — the caller awaits the install call and reloads) |
| `InstallProgress` | SSE-driven live install progress (subscribes via `subscribeToInstallation`, falls back to `getInstallationStatus` polling); used by the legacy, unrouted `pages/Services/Manage.tsx` |
| `InstallProgressModal` | Simpler progress modal (logs + status only, no SSE wiring itself — caller feeds it `logs`/`status` props) |
| `EditValuesModal` | Loads and edits a component's `values.yaml` via `YamlEditor`, saves through `updateComponentFile`, and offers a full uninstall+reinstall rollout |
| `LogsModal` | Generic "fetch and show logs" modal; takes a `getLogsFunction` prop so any catalog can reuse it |
| `YamlEditor` (+ `YamlFormRenderer`) | Dual-mode values editor: structured form view generated from parsed YAML, or raw YAML text view: `parseYamlToFormData`/`convertFormDataToYaml` |
| `AppsBundleForm` | Preview + apply an Apps Bundle tarball against the registry/catalog (`previewAppsBundle`/`applyAppsBundle`); embedded in Management's "Apps bundle" tab |
| `InfrastructureConfig` | Infra-level config editor, used from Cluster Management |
| `ConfirmDialog` | App-wide confirm() replacement (`useConfirm()` hook via `ConfirmProvider`) |
| `DumpRestoreModal` | Database dump/restore trigger, used only from `DatabaseAppPage` |
| `WhatsNewModal` | Release-notes popup shown once per new `platform_version` |
| `AssistantWidget/` (`AssistantBubble`, `AssistantPanel`, `AssistantMessage`, `ActionApprovalCard`) | Platform Assistant floating chat: launcher bubble, chat panel with SSE-driven connection-state UI and a Stop button, message rendering, and inline human-approval cards for pending mutating tool calls. Mounted by `AssistantProvider` only when feature-flagged+admin. See [`pages/assistant.md`](pages/assistant.md). |
| `GlobalSearch/GlobalSearchOverlay` | Catalog/page fuzzy-search overlay, opened via `GlobalSearchContext`; feature-flagged by `globalSearchEnabled` |

See [`pages/assistant.md`](pages/assistant.md) for the Platform Assistant's settings page (`/assistant/settings`) and API client.

## API client conventions (`frontend/src/services/`)

- `services/api/client.ts` — the shared `axios` instance (`api`), baseURL from `VITE_API_URL` (empty string in dev, relies on the Vite proxy), `withCredentials: true`, 10-minute timeout (installs are long-running). A request interceptor injects `Authorization: Bearer <token>` via an injected `_getAccessToken` callback (wired by `AuthContext`, not imported directly, to avoid a circular import). A response interceptor retries a single 401 after one silent token refresh, then calls `_onAuthExpired` (also wired by `AuthContext`) if the retry still 401s.
- `services/api/index.ts` — barrel file; re-exports every domain module (`clusters`, `appsBundle`, `registry`, `catalog`, `components`, `commonBs`, `gateway`, `databases`, `installations`, `inference`, `huggingface`, `management`, `gpuOperator`, `backups`, `dumps`, `configBackups`, `skills`, `assistant`, `n8n`) plus `getReleaseNotes`. This is what pages import as `from '../../services/api'` (or `@/services/api`) — it replaced a former monolithic `services/api.js`.
- `services/api/catalogFactory.ts` — one generic `makeCatalogApi(catalog)` factory shared by `commonBs.ts`, `databases.ts`, and `gateway.ts` (and directly by `components.ts`), keyed off `CATALOG_BASE`: `components` → `/api/components`, `common-bs` → `/api/common-bs/components`, `gateway` → `/api/gateway/components`, `databases` → `/api/databases`. This is why install/status/logs/variables calls look identical across Services, Databases, and the generic Categories/Inference-gateway pages — they're the same generated client hitting a different base path.
- `services/api/installations.ts` — `getInstallationStatus`, `cancelInstallation`, and `subscribeToInstallation` (an `EventSource` wrapper reading `/api/installations/{name}/stream`, auth token passed as a query param since `EventSource` can't set headers).
- `services/authApi.ts` — separate `axios` instance (not the interceptor-wrapped `api`) for `/api/auth/*`: `login`, `refreshAccessToken` (de-duped via a shared in-flight promise, since refresh tokens are single-use/rotating), `logout`, `getMe`, `getAuthConfig`, `startSsoLogin`.
- `services/authTokens.ts` — plain localStorage/sessionStorage helpers (`getAccessToken`/`getRefreshToken`/`setTokens`/`clearTokens`); access token in `sessionStorage` (cleared per-tab), refresh token in `localStorage` (survives across tabs/reloads).
- `services/mcpApi.ts` — client for the MCP Store feature (`/api/mcp/*`), including registry search/import and service-token minting (`createServiceToken`, used to generate `wpat_...` tokens for MCP server auth).
- `services/api/assistant.ts` / `services/api/n8n.ts` — Platform Assistant client (settings, tool catalog, skills allowlist, conversations, SSE streaming, stop/approve/reject, scheduled tasks) and its n8n instance-settings sub-client; see [`pages/assistant.md`](pages/assistant.md).

## Code map: route prefix → page dir → backend router

| Route prefix | Page dir | Backend router (`backend/app/api/`) |
|---|---|---|
| `/cluster` | `pages/Cluster/` | `clusters.py` |
| `/services` | `pages/Services/` | `common_bs_components.py` |
| `/databases` | `pages/Databases/` | `databases.py` |
| `/categories` | `pages/Categories/` (+ `Categories/Mcp/` for the `mcp` category) | `components.py` (generic), `mcp.py`/`mcp_proxy.py` (mcp category) |
| `/inference` | `pages/Inference/` | `inference.py`, `gpu_operator.py`, `gateway_components.py`, `huggingface.py`, `model_uploads.py` |
| `/apps` | `pages/Apps/` (placeholders) / `pages/Management/ManagementAppsBundle.tsx` (working UI) | `apps_bundle.py` |
| `/skills` | `pages/Skills/` | `skills.py` |
| `/management` | `pages/Management/` | `management.py`, `registry_credentials.py`, `backups.py`, `database_dumps.py`, `config_backups.py` |
| `/assistant` | `pages/AssistantSettings/` (+ `components/AssistantWidget/`) | `assistant.py`, `n8n.py` |
| `/release-notes` | `pages/ReleaseNotes/` | `release_notes.py` |
| `/auth/*` (+ `pages/Auth/LoginPage`) | `auth/`, `pages/Auth/` | `auth.py` |

See each page's doc under `docs/frontend/pages/` for per-page detail; architecture and backend-internal detail live in `docs/architecture/` and `docs/backend/`.
