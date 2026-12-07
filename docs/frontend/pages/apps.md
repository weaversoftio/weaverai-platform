# Apps pages

An Apps Bundle is a tarball of catalog components (charts, images, pipelines) used to sync a release into the registry/catalog on disk — the in-UI counterpart to the `Installation/create-apps-bundle.sh` / `create-installation.sh` scripts described in `docs/installer/overview.md`.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/apps/overview` | `AppsOverview` (`pages/Apps/Overview.tsx`) | Feature-flagged (`apps_section_flag` → `appsSectionEnabled`; redirects to `/cluster/overview` when off). Admins get the `AppsBundleForm` UI directly on this page; viewers get a read-only notice. |
| `/apps/manage` | redirect → `/apps/overview` | Legacy path, kept for old links/bookmarks. |

**The same `AppsBundleForm` UI is also embedded a second place**: Management's "Apps bundle" sub-tab (`pages/Management/ManagementAppsBundle.tsx`, no dedicated route — see `pages/management.md`). `/apps/overview` and Management → Apps bundle are two entry points to the same underlying form.

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Apps/Overview.tsx` + `frontend/src/pages/Management/ManagementAppsBundle.tsx` + `frontend/src/components/AppsBundleForm/` (shared implementation) |
| Backend router | `apps_bundle.py` (`/api/apps-bundle/preview`, `/api/apps-bundle/apply`) |
| MCP tool file | `mcp/src/waip_mcp/tools/apps_bundle.py` |

## Key UI flows (in `AppsBundleForm`, reached via `/apps/overview` or Management → Apps bundle)

- **Import/preview**: user selects a `.tar.gz`; `previewAppsBundle` returns a manifest (`bundle_name`, `created_at`, per-component `path`/`has_image_tar`/`has_pipeline`/`chart_tgz_files`) without applying anything.
- **Select + configure**: components default to all-selected (`defaultPathsSelected`); the form also collects destination registry credentials (host/user/password/TLS verify) and the old registry host to rewrite image references from.
- **Apply/export**: `applyAppsBundle` pushes selected components' images to the destination registry and syncs their catalog files (charts/pipelines) onto disk.

Gated by the `apps_section_flag` frontend-only UX flag (see [feature-flags.md](../../architecture/feature-flags.md)) for the `/apps/overview` entry point; the Management-tab entry point is unconditional.
