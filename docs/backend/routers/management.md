# Management

The admin console's back end: user/role CRUD, a raw file browser/editor over
every catalog component's directory (any `component_type`), and container
image scan/push/tag-rewrite tooling. This is the lowest-level, most
trust-sensitive router in the catalog — it edits `pipeline.yaml`/`values.yaml`
directly rather than going through a component's own install form.

**Mounted at:** `/api/management`

## Code map

- Backend: `backend/app/api/management.py`, `backend/app/services/management_service.py`
- Frontend: `frontend/src/pages/Management/`
- MCP tool: `mcp/src/waip_mcp/tools/management.py`

## Key endpoints

| Method & path | Purpose |
|---|---|
| `GET /api/management/roles` \| `/users` | List roles / users (admin) |
| `POST /api/management/users` | Create a user (username/password/role) |
| `PUT /api/management/users/{id}` | Update role/password/active flag |
| `DELETE /api/management/users/{id}` | Delete a user (blocked if it's the last active admin); also cascades revocation of that user's refresh/access tokens and detaches their service tokens |
| `GET /api/management/components` | List every component across **all** catalog directories (generic + common-bs + gateway + databases-catalog) |
| `GET /api/management/components/{type}/{name}/files` | List files in a component directory |
| `GET /api/management/components/{type}/{name}/files/{filename}` | Read raw file content |
| `PUT /api/management/components/{type}/{name}/files/{filename}` | Overwrite a file's content |
| `POST /api/management/components/{type}/{name}/files/{filename}/rollout` | Trigger a scoped rollout of a just-edited YAML file, with an explicit `strategy` (`httproute_only` restricted to `httproute.yaml`, or `full_reinstall`) and required `confirm: true` |
| `POST /api/management/components/{type}/{name}/files` | Upload a file (text or binary) into a component directory |
| `DELETE /api/management/components/{type}/{name}/files/{filename}` | Delete a file |
| `POST /api/management/components/{type}` | Create a new component with a skeleton `pipeline.yaml` |
| `DELETE /api/management/components/{type}/{name}` | Delete an entire component directory |
| `GET /api/management/components/{type}/{name}/images` | Scan the component's YAML for image references |
| `POST /api/management/images/push` | Upload a docker-archive tar and push it to the Zot registry via skopeo |
| `POST /api/management/components/{type}/{name}/images/preview-update` \| `/apply-update` | Preview/apply a tag change at a given YAML path |

## Notes

- `management.py` defines its **own** local `require_admin(request)` function
  (reads `request.state.role` directly) rather than importing
  `app.auth.require_admin` — same effective check, different code path from
  every other router in this doc set. Worth knowing if you're grepping for
  "the" admin dependency.
- The file-rollout endpoint is deliberately narrow: it only accepts YAML files,
  refuses `component_type == "gateway"`, requires the component to already be
  `installed`, and requires explicit `confirm: true` in the body — it's meant
  for "I hand-edited `httproute.yaml`/`values.yaml` in the file browser, now
  reconcile the cluster" rather than a general re-run.
- Deleting the last active admin user is blocked at the API level (a
  `Cannot delete the last active admin user` 400), independent of any DB
  constraint.
- This router edits the same on-disk catalog that `pipeline_parser.py` reads
  for every install — a bad hand-edit here surfaces as an install failure
  later, not immediately.

## Services

- `management_service.py` — all file/user/image logic (`list_all_components`, `list_component_files`, `read/write/create/upload/delete_component_file`, `create/delete_component`, `scan_component_images`, `push_image_to_registry`, `preview/apply_image_update`).
- `registry_push.py` — the skopeo push used by `/images/push` (see [overview.md](../overview.md)).
- `installation_service.py` — used only by the file-rollout endpoint to kick off the reinstall.

## Auth / RBAC

`/api/management` is **not** in the middleware's `viewer_allowed_prefixes`, so
a viewer gets 403 on every route here, including plain GETs — this router is
admin-only end to end regardless of the per-route `require_viewer`/local
`require_admin` mix seen in the code (some GETs use `require_viewer`, but the
middleware never lets a viewer's request reach them).
