# MCP Tool Files → Backend Routers

`mcp/src/waip_mcp/tools/` has one Python module per tool domain. This table maps each file to the backend router(s) it wraps, based on reading the `request("METHOD", "/api/...")` / `upload(...)` calls in each MCP tool file (`mcp/src/waip_mcp/tools/*.py`) against the `APIRouter(prefix=...)` declarations in `backend/app/api/*.py`. Every row below is **confirmed** by reading both sides unless the "confidence" column says otherwise.

Tool files actually present (differs from `mcp/README.md`'s prose grouping only in file boundaries, not coverage): `__init__.py`, `_generated.py`, `apps_bundle.py`, `auth.py`, `cluster_monitoring.py`, `clusters.py`, `common_bs_extras.py`, `components.py`, `gpu_operator.py`, `huggingface.py`, `inference.py`, `installations.py`, `management.py`, `mcp_store.py`, `n8n.py`, `registry_creds.py`, `s3.py`, `security_audit.py`, `service_tokens.py`, `skills.py`.

| Tool file | Backend router(s) wrapped | Confidence | Notes |
|---|---|---|---|
| `apps_bundle.py` | `apps_bundle.py` (`/api/apps-bundle`) | Confirmed | Clean 1:1. Both tools (`apps_bundle_preview`, `apps_bundle_apply`) go through the `upload()` multipart helper, not `request()` — file path is read locally by the MCP process. |
| `auth.py` | `auth.py` (`/api/auth`) | Confirmed | Not 1:1 in mechanism: `auth_login`/`auth_logout` call the client's dedicated `login()`/`logout()` helpers (which manage in-process token state), not the generic `request()`. Only `auth_me` calls `GET /api/auth/me` directly. The router's other endpoints (`/config`, `/oidc/*`, `/login`, `/refresh`, `/tokens*`) are exercised indirectly (login/refresh) or by a different tool file entirely (`/tokens*` → see `service_tokens.py` below). |
| `cluster_monitoring.py` | `cluster_monitoring.py` (`/api/cluster-monitoring`) | Confirmed | Clean 1:1. |
| `clusters.py` | `clusters.py` (`/api/clusters`) | Confirmed | 1:1 by router, but the tool file spans multiple sub-resources under that one router: core CRUD (`/`, `/{id}/connect`, `/{id}`), `/current/overview*`, `/infrastructure/*` (list/install/pod-logs — a distinct sub-area of the same file), `/gateway/info`, `/headlamp/*`, `/mark-wizard-completed`, and `/{cluster_id}/kubeconfig` (admin-only, added alongside service tokens per `mcp/docs/AGENT_CONTROL.md`). All confirmed present in `backend/app/api/clusters.py`. |
| `common_bs_extras.py` | `common_bs_components.py` (`/api/common-bs/components`) **and** `gateway_components.py` (`/api/gateway/components`) | Confirmed | Not 1:1 — this one tool file straddles two backend routers. `common_bs_with_httproute`, `common_bs_main_ui_route`, `common_bs_auto_install_all`, `common_bs_services` hit `/api/common-bs/components/*`; `gateway_services` hits `/api/gateway/components/{name}/services`. |
| `components.py` | `components.py` (`/api/components`), `databases.py` (`/api/databases`), `gateway_components.py` (`/api/gateway/components`), `common_bs_components.py` (`/api/common-bs/components`) | Confirmed | By design, not 1:1: a single `catalog: Literal["components","databases","gateway","common-bs"]` parameter selects the base path (`_CATALOG_PATHS` dict in the tool file), so one tool module fronts four backend routers that share a nearly-identical CRUD/lifecycle shape. |
| `gpu_operator.py` | `gpu_operator.py` (`/api/gpu-operator`) | Confirmed | Clean 1:1. |
| `huggingface.py` | `huggingface.py` (`/api/huggingface`) | Confirmed | Clean 1:1. |
| `inference.py` | `inference.py` (`/api/inference`) | Confirmed | Clean 1:1. |
| `installations.py` | `installations.py` (`/api/installations`) | Confirmed | Clean 1:1, but two access patterns: `installations_status`/`installations_cancel`/`installations_wait` poll `GET .../status` via `request()`; `installations_stream` instead opens the `/api/installations/{name}/stream` SSE feed directly with a streaming HTTP client. |
| `management.py` | `management.py` (`/api/management`) | Confirmed | Clean 1:1 for routing, but wide: roles, users CRUD, components overview, per-component file CRUD + rollout, component create/delete, and image scan/push/preview-update/apply-update all live under this one router and this one tool file. `management_image_push` uses `upload()` (multipart), the rest use `request()`. |
| `mcp_store.py` | `mcp.py` (`/api/mcp`) | Confirmed | Naming trap: this is the in-platform **MCP Store** catalog (third-party MCP servers users can install/publish into their clusters), a completely different thing from `waip-mcp` itself or `dev-mcp`. All calls are clean `GET`/`POST`/`DELETE` on `/api/mcp/*` (list, get, installed, install, uninstall, publish, publish-external, refresh-tools, tools, audit, versions, delete-version, registry search/get/import). No `_proxy` or `dev-apps` tools exist in the MCP server at all — see gap note below. |
| `n8n.py` | `n8n.py` (`/api/n8n`) | Confirmed | Clean 1:1. Instance settings (`n8n_instances_list`/`n8n_instance_upsert`) mirror `skills.py`'s Open WebUI instance-settings shape; the rest are workflow/execution CRUD pass-through calls, each returning n8n's raw JSON (n8n's separate `/credentials` API is deliberately never wrapped — it returns secret-shaped data). |
| `registry_creds.py` | `registry_credentials.py` (`/api/registry-credentials`) | Confirmed | Clean 1:1. |
| `security_audit.py` | `security_audit.py` (`/api/security-audit`) | Confirmed | Clean 1:1. |
| `s3.py` | `s3.py` (`/api/s3`) | Confirmed | **Not** 1:1 in a different sense than the router-spanning cases above: only `s3_buckets_list` (`GET /api/s3/buckets`) and the internal `_get_creds()` helper (`GET /api/s3/buckets/{ns}/{secret}/credentials`) go through the backend router at all. The rest of the tools in this file (`s3_objects_list`, `s3_object_head/upload/download/delete/presign`) talk **directly to Garage via boto3** using credentials fetched once and cached in-process for 5 minutes — they never touch `/api/s3/*` per call. |
| `service_tokens.py` | `auth.py` (`/api/auth/tokens`) | Confirmed | Not a dedicated backend router — this tool file is a thin wrapper around the `/tokens` sub-path of the `auth.py` router (`POST/GET/DELETE /api/auth/tokens[/{id}]`), which has no `APIRouter` of its own. |
| `skills.py` | `skills.py` (`/api/skills`) | Confirmed | Clean 1:1 by router, but very wide: skill CRUD, versions/files, overlay, upload preview→import (two-step staging), marketplace status/sources/browse/preview, and Open WebUI bridge (instances, sync-tool, attachments, attach/detach) are all sub-paths of this one router, matching the breadth described in [backend/routers/skills.md](../backend/routers/skills.md). |
| `_generated.py` | none (placeholder) | Confirmed | Codegen output from `mcp/scripts/sync_from_openapi.py`; holds stub tools for backend endpoints not yet covered by a hand-written tool file. Empty/placeholder until a `--write` sync run finds a gap. |

## Backend routers with no corresponding MCP tool file

Observed while cross-referencing `backend/app/api/` against the tool files above — listed for completeness, not exhaustively investigated:

- `assistant.py` (`/api/assistant`) — gated by `ASSISTANT_FLAG`; admin-only UI-support endpoints for the Platform Assistant itself (conversations, settings, tool-catalog/skills-allowlist listing), not agent-facing, so intentionally left un-wrapped by `sync_from_openapi.py`
- `catalog.py` (`/api/catalog`)
- `model_uploads.py` (`/api/model-uploads`) — direct-to-S3 model upload flow for inference; no MCP tool wrapper
- `backups.py` (`/api/backups`, `/api/restores`) — gated by `BACKUP_FLAG`
- `database_dumps.py` (`/api/database-dumps`) — gated by `BACKUP_FLAG`
- `config_backups.py` (`/api/config-backups`)
- `release_notes.py` (`/api/release-notes`)
- `mcp_proxy.py` (`/api/mcp-proxy`) — the runtime proxy side of the MCP Store (routing installed MCP servers' traffic), as opposed to `mcp.py`'s catalog/lifecycle side that `mcp_store.py` wraps
- `dev_apps.py` (`/api/dev-apps`) — scaffolding endpoint used by the separate `dev-mcp` server, not `waip-mcp` (see `docs/mcp/overview.md`)

Run `mcp/scripts/sync_from_openapi.py` (dry-run, no `--write`) for the authoritative, automatically-generated list of uncovered endpoints — this table is a manually-derived snapshot and can drift.

## See also

- `docs/mcp/overview.md`
- `mcp/README.md` — tool groups section
- `mcp/docs/AGENT_CONTROL.md` — architecture diagram of the same mapping, endpoint-oriented rather than file-oriented
- `mcp/scripts/sync_from_openapi.py` — authoritative coverage audit
