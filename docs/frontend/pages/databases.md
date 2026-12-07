# Databases pages

Lists and manages the `databases` catalog (e.g. Postgres/Redis/etc. under `Installation/apps/database/`). Structurally a near-mirror of the Services pages (`pages/Services/*`), plus a Dump/Restore action that Services doesn't have. `CategoryAppPage` (from the generic Categories flow) redirects here for any component whose category is `database`.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/databases/overview` | `DatabasesOverview` | Grid of database components (`getDatabases`) |
| `/databases/:componentName` | `DatabaseUI` | Fullscreen iframe to the database's own web UI (if any), once installed |
| `/databases/:componentName/app` | `DatabaseAppPage` | Full detail page: install/uninstall/reinstall, pipeline variables, pods, logs, files, plus **Dump / Restore** |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Databases/` |
| Backend router | `databases.py` (`/api/databases/*`); dump/restore actions hit `database_dumps.py` (`/api/database-dumps/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/` — no dedicated `databases.py` observed; likely covered by the generated client (`tools/_generated.py`) |

## Key UI flows

- Same install pattern as Services: `DatabaseAppPage` opens `InstallConfirmModal` (catalog `databases`) on install, calls `installCommonBsComponent`-equivalent for this catalog, then reloads. No SSE progress mounted here either.
- **Dump / Restore**: a "Dump / Restore" button opens `DumpRestoreModal` (`components/DumpRestoreModal/`), which drives the `/api/database-dumps/*` endpoints — this button is itself gated by the `BACKUP_FLAG`/`backup_enabled` feature flag (`useFeatures().backupEnabled`), even though the page/route itself is not.
- UI access (`DatabaseUI`) follows the identical `ensureDatabaseHttpRoute` → sandboxed iframe → `UiLinkContext` pattern as `ComponentUI` in Services.

## Feature-flag dependency

The Dump/Restore action is hidden when `backup_enabled` is false (`BACKUP_FLAG` off); the rest of the page works regardless.
