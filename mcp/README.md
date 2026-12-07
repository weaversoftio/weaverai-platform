# waip-mcp — WeaverAI Platform MCP Server

Wraps the WAIP REST API as MCP tools so agents can `check / verify / update / deploy / manage` apps without screen-driving the UI.

## Install

```bash
cd weaverai_platform/mcp
uv sync
uv run waip-mcp --check
```

## Configure (Claude Code / Desktop)

Add under `mcpServers` in `~/.claude.json` (or Claude Desktop's `claude_desktop_config.json`):

```json
{
  "waip": {
    "type": "stdio",
    "command": "uv",
    "args": ["run", "--directory", "/abs/path/to/weaverai_platform/mcp", "waip-mcp"],
    "env": {
      "WAIP_BASE_URL": "https://weaverai.platform.example.com"
    }
  }
}
```

Env vars:
- `WAIP_BASE_URL` — platform base URL (default `https://weaverai.io`; set it to your own platform URL, e.g. `https://weaverai.platform.example.com`)
- `WAIP_TLS_VERIFY` — `false` to skip cert verification (default `true`)
- `WAIP_TIMEOUT_SEC` — per-request timeout (default `60`)
- `WAIP_TOKEN` — long-lived service token (`wpat_...`). When set, MCP skips interactive login and sends this bearer on every request. Mint via `service_token_create` (admin) or `POST /api/auth/tokens`.

## Auth

Two modes:

1. **Service token (recommended for agents)** — set `WAIP_TOKEN=wpat_...` in env. No `auth_login` needed.
2. **Interactive** — `auth_login(username, password)` once per session. Tokens stay in-process; auto-refresh on 401. `auth_logout` clears them.

Mint a service token:

```text
auth_login("admin", "...")
service_token_create(name="my-agent", role="admin", expires_in_days=90)
# -> {"token": "wpat_...", ...} -- copy it, set WAIP_TOKEN, restart MCP
```

## Tool groups

- **auth** — `auth_login`, `auth_logout`, `auth_me`
- **components** (works for `components` / `databases` / `gateway` / `common-bs` catalogs via `catalog` arg) — list, installed, with_ui, status, variables, install, uninstall, clear_state, restart, ensure_httproute, deployment, installation_logs, pod_logs, pod_describe, pod_kill, url, values_put
- **installations** — status, cancel, **wait** (polls until terminal)
- **apps_bundle** — preview, apply
- **clusters** — list, current, overview / overview_fast / overview_slow, test, create, connect, delete, infrastructure_list / install / pod_logs, gateway_info, headlamp_url / set_hostname, mark_wizard_completed
- **registry_creds** — list, create, delete, sync
- **management** (admin) — roles_list, users_list/create/update, components_overview, files_list/get/put/delete/upload, files_rollout, component_create/delete, images_scan, image_push, image_preview_update / apply_update
- **inference** — list, deploy, get, status, update, delete, restart, stop, logs, httproute, add_to_gateway, model_source_nodes
- **hf** (HuggingFace) — ensure_pvc, download, jobs_list, job_logs/stop/delete, pvc_delete, models_list
- **gpu_operator** — status, resources, mig_capabilities, install, uninstall, config_get/put, apply, values_get/put, installation_logs
- **s3** — `s3_buckets_list`, `s3_objects_list`, `s3_object_head/upload/download/delete/presign`. Reads Garage S3 credentials from `*-bucket-secret` Kubernetes Secrets via the platform; `bucket_ref` is `"<namespace>/<secret_name>"`.
- **service_tokens** (admin) — `service_token_create`, `service_tokens_list`, `service_token_revoke`
- **clusters** also exposes `clusters_kubeconfig(cluster_id, save_to_path?)` — admin-only kubeconfig export.
- **installations** also exposes `installations_stream` — consumes the `/api/installations/{name}/stream` SSE feed live.
- **common_bs_extras** — `common_bs_with_httproute`, `common_bs_main_ui_route`, `common_bs_auto_install_all`, `common_bs_services`, `gateway_services`.
- **skills** (Agent Skills; requires `SKILLS_FLAG=true` on the backend) — `skills_list/get/versions/files/file_read/set_overlay/delete/delete_version`; upload via `skills_upload_preview` → `skills_import`; marketplace via `skills_sources_list/add/update/delete`, `skills_marketplace_status/browse/preview`; Open WebUI delivery via `skills_bridge_status`, `skills_instances_list`, `skills_instance_upsert`, `skills_sync_tool`, `skills_remove_tool`, `skills_attachments`, `skills_attach`, `skills_detach`.

  Importing is deliberately two-step — a preview returns a `staging_token` plus the file tree and `warnings`, and nothing is published until `skills_import` is called with that token. Read the warnings first: a skill can ship executable `scripts/` that an agent may later be told to run. Attaching takes effect immediately with no Open WebUI redeploy.

## Replicating today's CoWorker work

```text
auth_login("admin", "...")
components_list(catalog="components")              # confirm 'coworker' present
components_status("coworker")                      # state == "installed"
management_files_get("components", "coworker", "values.yaml")
# ... edit values.yaml ...
management_files_put("components", "coworker", "values.yaml", new_yaml)
components_install("coworker", reinstall_upgrade=True)
installations_wait("coworker", timeout_sec=600)    # polls; returns final_state + log tail
components_deployment("coworker")                  # verify replicas
```

## Check

```bash
uv run python -c "import waip_mcp, waip_mcp.server"
```

## Coverage audit / codegen

```bash
WAIP_BASE_URL=http://localhost:9000 \
  uv run python scripts/sync_from_openapi.py            # dry-run report
uv run python scripts/sync_from_openapi.py --write      # regenerate _generated.py
```

Compares the backend's `/openapi.json` against `request("METHOD", "/api/...")` calls
in `tools/*.py` and writes baseline tool stubs for any missing endpoints into
`tools/_generated.py`. Re-run after backend API changes.

## Notes / limits

- `installations_stream` consumes the SSE feed live; `installations_wait` polls `/status` and is kept for non-streaming use cases.
- Multipart uploads (`apps_bundle_apply`, `management_image_push`, `s3_object_upload`) read the file from the MCP process — file path must be readable locally.
- Viewer-role users (incl. viewer service tokens) get a typed `ForbiddenError` on admin-only tools.
- S3 credentials are fetched on demand from the backend and cached in-process for 5 minutes; never written to disk.
