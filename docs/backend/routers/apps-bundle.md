# Apps bundle

Upload and apply a WeaverAI **AppsBundle** archive — the catalog bundle
produced by `Installation/create-apps-bundle.sh` (see
`docs/installer/overview.md`) — into a running platform: extract,
optionally push its bundled container images to a target registry via
skopeo, sync its catalog files (`pipeline.yaml`/charts/manifests) onto the
catalog root, and rewrite the old registry host in YAML to the new one.

**Mounted at:** `/api/apps-bundle`

## Code map

- Backend: `backend/app/api/apps_bundle.py`, `backend/app/services/apps_bundle_service.py`, `backend/app/services/registry_push.py`, `backend/app/services/archive_utils.py`
- Frontend: no dedicated page identified under `frontend/src/pages/`; likely a Management-adjacent upload flow.
- MCP tool: `mcp/src/waip_mcp/tools/apps_bundle.py`

## Key endpoints

| Method & path | Purpose |
|---|---|
| `POST /api/apps-bundle/preview` | Extract the uploaded `.tar`/`.tar.gz` to a temp dir, return `manifest.json` — no catalog changes |
| `POST /api/apps-bundle/apply` | Extract + apply: push images (`push_images`), sync catalog files (`sync_catalog`), rewrite registry host in YAML (`rewrite_images`), with `registry_host`/`registry_user`/`registry_password`/`dest_tls_verify`/`old_registry_prefix` controlling the push/rewrite, and an optional `selected_paths_json` to apply only a subset of the bundle |

## Notes

- `preview` is read-only by design (extracts into a `tempfile.TemporaryDirectory`
  that's cleaned up on return) so an admin can inspect a bundle's manifest
  before committing to `apply`.
- `apply` is the multi-step operation: `apps_bundle_service.apply_apps_bundle()`
  extracts the tar (`archive_utils.safe_extract_tar`, path-traversal-safe),
  locates the bundle root by finding `manifest.json`, then (per the boolean
  flags) pushes any bundled `docker-archive` image tars to `registry_host` via
  `registry_push.push_docker_archive_to_registry()`, copies catalog files onto
  `get_catalog_root()`, and rewrites `old_registry_prefix` → `registry_host` in
  every YAML file under the synced tree via
  `registry_push.rewrite_yaml_tree_for_registry()` (skipping `templates/` dirs,
  i.e. raw Helm chart templates aren't touched — only rendered/static YAML).
- Neither endpoint declares a `require_viewer`/`require_admin` dependency in
  code; see the RBAC note below — this router is effectively admin-only via
  the global middleware regardless.

## Services

- `apps_bundle_service.py` — extraction, manifest loading, the full apply orchestration.
- `registry_push.py` — skopeo-based image push and YAML registry-host rewriting (shared with [management.md](management.md)'s image push).
- `archive_utils.py` — `safe_extract_tar` (path-traversal-guarded tar extraction), reused wherever an uploaded archive is unpacked (also used by `skill_catalog.py`).

## Auth / RBAC

`/api/apps-bundle` is **not** in the middleware's `viewer_allowed_prefixes`,
so it's admin-only end to end (403 for viewers on both routes, POST-only
anyway). There's no per-route dependency in the code itself — the global
middleware is the sole enforcement point here.
