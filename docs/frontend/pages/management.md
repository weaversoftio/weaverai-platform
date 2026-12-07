# Management page

A single sub-tabbed admin page (`ManagementPage`) for platform-level operations that don't belong to any one catalog component: cluster identity, users/roles, registry credentials, raw catalog file editing, image scanning, apps-bundle sync, and (when enabled) backups. Viewers get a read-only "ask an admin" message instead of the tabs (`isReadOnlyRole(localStorage.weaverai_role)` from `auth/roles.ts`).

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/management` | `ManagementPage` | Single route; the active sub-tab is local component state (`activeSubTab`), not reflected in the URL |
| `/backups/*` | redirect → `/management` | Legacy path kept for old bookmarks/links |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Management/` (+ `frontend/src/pages/Backups/` for the backup-flagged tabs, reused here) |
| Backend router | `management.py` (users/roles/files/images), `registry_credentials.py`, `apps_bundle.py`, `backups.py`, `database_dumps.py`, `config_backups.py` |
| MCP tool file | `mcp/src/waip_mcp/tools/management.py`, `registry_creds.py`, `apps_bundle.py` |

## Sub-tabs

| Tab id | Label | Component | What it does |
|---|---|---|---|
| `cluster` | Cluster | `ClusterManagement` (`embedded`) | Read-only cluster identity/connection info, reused from `pages/Cluster/Management.tsx` |
| `apps-bundle` | Apps bundle | `ManagementAppsBundle` → `AppsBundleForm` | Preview/apply an Apps Bundle tarball against the registry and catalog files (see `pages/apps.md`) |
| `registries` | Registries | `ManagementRegistries` | CRUD registry credentials (host/user/password/TLS-verify), plus a "sync" action that pushes a credential into a chosen set of namespaces (default `platform,gpu-operator`) as an image-pull secret |
| `users` | Users & Roles | `ManagementUsers` | CRUD platform users and their roles (`admin`/`viewer`), backed by `/api/management/users` + `/api/management/roles` |
| `files` | Files | `ComponentsFiles` | Directory/file browser and editor over any catalog component's on-disk files (`getManagementComponents` → `getComponentFiles`/`getComponentFileContent`/`updateComponentFile`), with a rollout action to apply an edited file |
| `images` | Images | `ComponentsImages` | Scans a component's manifests for container image references, previews a proposed tag/digest update (diff view), and applies it or pushes the image to a registry |
| `backups` *(flagged)* | Backups | `BackupsOverview` (`embedded`, `pages/Backups/Overview.tsx`) | Unified view over both Velero-backed app backups and logical database dumps: install Velero, create/delete/download/import either kind, a merged history table (with a type filter) and a merged restores table, schedules (app backups only), and shared backup/dump storage targets |
| `app-configs` *(flagged)* | App Configs | `AppConfigs` (`embedded`, `pages/Backups/AppConfigs.jsx`) | Backup/restore of component configuration (as opposed to data) |
| `feedback` | Inbox | `ManagementFeedback` | In-app feedback list with a status dropdown (`new`/`replied`/`closed`) and a hint when mail is not set up. The Inbox table shows 10 rows per page (`InboxPager`) with client-side filters (date range, type and status) over the latest 500 rows, and dates as dd/mm/yyyy (`inboxUtils.ts`); backed by `/api/feedback` (see `backend/routers/feedback.md`). The recipients form for feedback mail stays in the Platform tab. The tab id stays `feedback` so `?tab=feedback` links work |

## Feature-flag dependency

The `backups` and `app-configs` tabs only appear in `SUB_TABS` when `useFeatures().backupEnabled` is true (backend `BACKUP_FLAG`). All other tabs are always shown to admins.
