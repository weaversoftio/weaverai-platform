# Backups

Three related routers, all gated by the same feature flag: **app backups**
(`backups.py` — Velero volume snapshots + restore, plus S3 storage targets
and schedules), **database dumps** (`database_dumps.py` — portable
engine-native `pg_dump`/RDB/snapshot exports, distinct from Velero), and
**config backups** (`config_backups.py` — an app's ConfigMaps/Secrets as a
gzipped YAML archive). All three store into the same `BackupStorageTarget`
(Garage/S3) target. For the underlying mechanics — how Garage gets
provisioned, why the default target used to have null credentials, the
Velero/db-dump/DCS dependency chain — see **`docs/garage-backup-system.md`**;
this page only covers the HTTP surface.

**Mounted at:** `/api/backups`, `/api/restores`, `/api/database-dumps`, `/api/config-backups`

**Feature flag:** `BACKUP_FLAG` (`settings.backup_flag`) — none of these four
routers are registered when off (404, not 403). When on, `main.py` also runs
`reconcile_stale_dumps()` at startup, which marks any dump/restore/config-backup/
config-restore row still `running`/`pending` as `failed` (their worker threads
are in-memory and don't survive a backend restart).

## Code map

- Backend: `backend/app/api/backups.py`, `backend/app/api/database_dumps.py`, `backend/app/api/config_backups.py`, `backend/app/services/backup_service.py`, `backend/app/services/db_dump_service.py`, `backend/app/services/config_backup_service.py`
- Frontend: `frontend/src/pages/Backups/`
- MCP tool: no dedicated wrapper found in `mcp/src/waip_mcp/tools/` (only `apps_bundle.py` incidentally matches a "backup" grep, unrelated); not currently exposed to MCP agents.

## Key endpoints — `/api/backups` + `/api/restores`

| Method & path | Purpose |
|---|---|
| `GET /api/backups/capabilities` | Whether Velero is installed, CSI VolumeSnapshotClasses available, S3 target ready |
| `POST /api/backups/install-velero` | Install the Velero common-bs component + ensure a default Garage target |
| `GET/POST/DELETE /api/backups/targets` | CRUD for `BackupStorageTarget` rows |
| `GET/POST/PUT/DELETE /api/backups/schedules` | CRUD for Velero `Schedule` CRs (cron-based recurring backups) |
| `POST /api/backups/import` | Upload a `.weaverbackup` archive, unpack into the bucket, register it (must precede `/{backup_id}` in route order) |
| `GET/POST /api/backups` | List / create an on-demand app backup |
| `GET/DELETE /api/backups/{id}` | Get / delete one backup |
| `GET /api/backups/{id}/download` | Stream the backup as a `.weaverbackup` tarball |
| `GET/POST /api/restores` | List / start a restore job (`source_backup_name`, `target_namespace`, `mode`, optional `target_cluster_id` for cross-cluster restore) |
| `GET /api/restores/{id}` | Get one restore job |

## Key endpoints — `/api/database-dumps`

| Method & path | Purpose |
|---|---|
| `GET /api/database-dumps/dumpable` | Installed databases/apps that support logical dump/restore |
| `GET/POST /api/database-dumps` | List / start a dump (`db_name`, `method`, optional `target_id`) |
| `GET/DELETE /api/database-dumps/{id}` | Get / delete a dump (also removes the S3 object if present) |
| `GET /api/database-dumps/{id}/download` | Download the dump file |
| `POST /api/database-dumps/import` | Upload an existing dump file and register it |
| `POST /api/database-dumps/restore` | Restore a completed dump (`dump_id`, optional `target_db`) |
| `GET /api/database-dumps/restores/all`, `/restores/{id}` | List / get restore jobs |

### Dump target configuration (diagnose + override)

A dump's exec target is resolved from several places that used to be invisible:
the driver registry's label-selector template, the component's namespace, and the
`RELEASE_NAME` persisted by the install pipeline. When any is wrong the only
symptom was `No pod found for '<app>' in <namespace>` — most often because a
component adopted via `component_claim_service` never gets install variables
written, so the release falls back to the catalog name. These endpoints make that
resolution inspectable and correctable.

| Method & path | Purpose |
|---|---|
| `GET /api/database-dumps/config/{db_name}?method=&probe=` | Resolved locator with per-field provenance, live pod matches, secret probe, scrubbed commands, and — on zero matches — the helm releases and `app.kubernetes.io/instance` values that *do* exist in the namespace |
| `PUT /api/database-dumps/config/{db_name}?method=` | Replace the locator override, then return a **fresh** diagnosis |
| `DELETE /api/database-dumps/config/{db_name}?method=` | Clear the override, then return a fresh diagnosis |
| `POST /api/database-dumps/config/{db_name}/reveal?method=` | Admin-only: unredacted credentials + commands |

- The `config/` path segment is **required**, not cosmetic: a bare `/{db_name}`
  would collide with `GET /{dump_id}: int` and 422 on a non-numeric name.
- `GET` returns **200 even with no cluster connected** or a failed probe — the
  static half of the resolution plus `verdict`/`probe_error` is exactly what you
  need then. Only an unknown `(db_name, method)` is a 404.
- `PUT` is a **full replace**: omitted fields are cleared, `""` normalizes to
  NULL ("use the default"). Clearing one field means PUTting without it, which is
  why `DELETE` takes no field list.
- Validation collects **every** problem into
  `400 {detail, field_errors}` rather than failing on the first, so a form can
  mark all bad inputs at once. It deliberately does *not* reject a selector that
  matches no pods or a namespace that doesn't exist — that is the state an admin
  is iterating out of; those come back as `warnings` on the diagnosis.
- Reveal is a **POST, not a GET**, on purpose: `authz_middleware` rejects viewers
  on any non-GET *before* consulting its read-only prefix allowlist, so reveal
  can never be opened to viewers by adding this prefix to
  `viewer_allowed_prefixes`. It also keeps plaintext out of browser history and
  proxy access logs. Each call logs an audit line.
- Overrides live in their own `dump_config_overrides` table (unique on
  `(db_name, method)`), not in `InfrastructureComponent.install_variables_json` —
  that blob is the install pipeline's namespace, merge-clobbered on every
  reinstall, and has no per-method granularity (gitea/open-webui need different
  values for their `db` and `native` methods).

## Key endpoints — `/api/config-backups`

| Method & path | Purpose |
|---|---|
| `GET /api/config-backups/backupable` | Installed apps whose Kubernetes config can be backed up |
| `GET/POST /api/config-backups` | List / start a config backup (`app_name`, optional `target_id`) |
| `GET/DELETE /api/config-backups/{id}` | Get / delete |
| `GET /api/config-backups/{id}/download` | Download the gzipped YAML archive |
| `POST /api/config-backups/import` | Upload an existing archive and register it |
| `POST /api/config-backups/restore` | Restore (`backup_id`, optional `target_namespace`) |
| `GET /api/config-backups/restores/all`, `/restores/{id}` | List / get restore jobs |

## Notes

- All three "start a backup/dump" endpoints check `backup_service.is_s3_ready()`
  first and 400 with a human-readable reason if the S3 target isn't usable —
  they don't silently queue a doomed job.
- Database dumps and config backups are explicitly **not** Velero — they're
  portable files an admin can download/upload/restore independent of any
  volume snapshot mechanism, sharing only the S3 target abstraction.
  `config_backups.py`'s docstring calls itself the "sibling" of
  `database_dumps.py`: dumps back up an app's *data*, config backups back up
  how it's *configured*.
- Import endpoints exist on all three so a backup/dump/config-archive
  produced out-of-band (or moved from another environment) can be registered
  without re-running the original backup.
- **Open WebUI dumps follow its configured database.** `db_dump_service` reads
  the running pod's `DATABASE_URL` / `DATABASE_*` env at dump time: SQLite
  dumps `webui.db` as before; if Open WebUI is pointed at PostgreSQL the dump
  is a `pg_dump -Fc` file instead. pg_dump/`pg_restore` aren't in the app image,
  so the Postgres dump is executed inside the postgres pod backing the
  `DATABASE_URL` host (found by resolving the host IP to a service
  ClusterIP/headless pod IP), falling back to the app container only if it
  ships pg_dump. No in-cluster postgres + no pg_dump in the image = the dump
  fails with an explicit error rather than silently capturing the wrong DB.

## Services

- `backup_service.py` — Velero CR management, S3 client/target helpers, `is_s3_ready`, schedule CRUD, backup/restore start + archive import/export.
- `db_dump_service.py` — per-engine dump/restore drivers, dumpable-target discovery, S3 object key/upload/fetch.
- `config_backup_service.py` — ConfigMap/Secret label-selector backup/restore, S3 object key/upload/fetch.

## Auth / RBAC

None of the three prefixes (`/api/backups`, `/api/restores`,
`/api/database-dumps`, `/api/config-backups`) is in the middleware's
`viewer_allowed_prefixes`, so all four routers are **admin-only end to end** —
a viewer gets 403 even on list/get GETs, despite the per-route
`require_viewer`/`require_admin` split visible in the code (that split only
matters if the middleware's prefix restriction is ever loosened).
