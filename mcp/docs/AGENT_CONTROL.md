# Agent Full-Control via MCP

This document describes how an agent (or any non-interactive client) can drive
the WeaverAI Platform end-to-end through the `waip-mcp` server: cluster ops,
component installs, inference deploys, S3 upload/download, kubeconfig export.

## Architecture

```
agent ──► waip-mcp (FastMCP, stdio)
              │
              ├──► WAIP backend  (FastAPI on :9000)
              │       ├── /api/auth/tokens          (service tokens)
              │       ├── /api/s3/*                 (Garage discovery)
              │       ├── /api/clusters/*           (incl. /kubeconfig)
              │       ├── /api/components|databases|gateway|common-bs/*
              │       ├── /api/inference/*          (vLLM/llama.cpp)
              │       ├── /api/huggingface/*
              │       ├── /api/installations/{n}/stream  (SSE)
              │       ├── /api/management/*         (admin: users/files/images)
              │       └── /api/gpu-operator/*
              │
              └──► Garage S3 (boto3, path-style addressing)
                      via creds discovered from K8s `*-bucket-secret`
```

MCP tools that wrap REST endpoints go through the backend's bearer auth.
S3 tools fetch credentials from the backend once (cached 5 min in-process)
then talk to Garage directly.

## Auth

Two modes, mutually exclusive per process:

### 1. Service token (recommended for agents)

```bash
export WAIP_TOKEN=wpat_...
```

Skip `auth_login`. Every request sends `Authorization: Bearer wpat_...`.
Long-lived; revoke via `service_token_revoke` or `DELETE /api/auth/tokens/{id}`.

Mint one (admin role required):

```text
auth_login("admin", "...")
service_token_create(name="my-agent", role="admin", expires_in_days=90)
# -> {"id": ..., "token": "wpat_xxx", "expires_at": ...}
```

The plaintext token is returned **once**; only the SHA-256 hash is stored.
List with `service_tokens_list` (no plaintext).

### 2. Interactive (humans)

```text
auth_login("admin", "...")
auth_me()
auth_logout()
```

Tokens kept in-process; auto-refresh on 401. `WAIP_TOKEN`, if set, takes
precedence over interactive tokens.

## End-to-end recipes

### Install + verify a component (with live progress)

```text
# 1. discover
components_list(catalog="components")
components_status("coworker")

# 2. configure
management_files_get("components", "coworker", "values.yaml")
management_files_put("components", "coworker", "values.yaml", new_yaml)

# 3. install + watch the SSE stream
components_install("coworker", reinstall_upgrade=True)
installations_stream("coworker", timeout_sec=900)
# -> {"events": [...], "terminal": "complete", "timed_out": false}

# 4. verify
components_deployment("coworker")
components_url("coworker")
```

### Deploy a vLLM model

```text
hf_ensure_pvc(namespace="inference", storage_size="200Gi")
hf_download(repo_id="Qwen/Qwen2.5-7B-Instruct", namespace="inference")
hf_jobs_list(namespace="inference")           # poll job until done

inference_deploy(
    name="qwen25-7b",
    model_name="Qwen/Qwen2.5-7B-Instruct",
    model_source="cluster",
    namespace="inference",
    replicas=1,
    gpu_resource="nvidia.com/gpu", gpu_count=1,
    context_window=8192,
)
inference_status("qwen25-7b")
inference_httproute("qwen25-7b", hostname="qwen.example.com")
inference_add_to_gateway("qwen25-7b")
inference_logs("qwen25-7b", tail_lines=200)
```

### S3 upload / download (Garage)

```text
s3_buckets_list()
# -> [{"namespace": "ai", "secret_name": "models-bucket-secret", "bucket_name": "models", "endpoint": "https://garage-api.example.com"}, ...]

s3_object_upload(
    bucket_ref="ai/models-bucket-secret",
    key="datasets/march.parquet",
    file_path="/data/march.parquet",
)

s3_objects_list(bucket_ref="ai/models-bucket-secret", prefix="datasets/")

url = s3_object_presign(
    bucket_ref="ai/models-bucket-secret",
    key="datasets/march.parquet",
    method="get",
    expires_sec=3600,
)
```

`bucket_ref` is always `"<namespace>/<secret_name>"`. Garage requires
path-style addressing — handled internally.

### Cluster control via kubeconfig

```text
clusters_list()
clusters_kubeconfig(cluster_id=1, save_to_path="~/.kube/waip-prod")
# -> {"path": "/Users/.../waip-prod", "size_bytes": 845}

# now run kubectl directly:
#   KUBECONFIG=~/.kube/waip-prod kubectl get pods -A
```

Kubeconfig export is admin-only and disables TLS verification (matches the
in-process Kubernetes client behaviour). Treat the file as a credential.

## Coverage audit

Backend endpoints are the source of truth. To keep MCP coverage in sync:

```bash
WAIP_BASE_URL=http://localhost:9000 \
  uv run python scripts/sync_from_openapi.py            # dry-run report
uv run python scripts/sync_from_openapi.py --write      # regenerate _generated.py
uv run python scripts/sync_from_openapi.py --spec /path/to/openapi.json --write
```

How it works:

1. Walks `src/waip_mcp/tools/*.py`, regex-extracts every
   `request("METHOD", "/api/...")` and `c.stream/request("METHOD", "/api/...")`
   call. Optional `@endpoint(method, path)` decorator metadata is also picked up.
2. Fetches `/openapi.json` (or loads `--spec` file) and enumerates every
   `/api/*` operation.
3. Normalizes path placeholders (`{name}` and `{int(name)}` both → `{}`).
4. Emits one async tool stub per missing endpoint into
   `tools/_generated.py`. Each stub has typed params for path/query, an
   optional `body: dict | None` for write methods, and an `@endpoint`
   tag so subsequent runs see it as covered.

Hand-promote a stub by deleting it from `_generated.py` and adding a
real tool elsewhere; the next sync run won't re-add it.

## Backend additions (this PR)

### Service tokens — `wpat_` bearer

- Model: `ServiceToken(id, name, token_hash, role_id, created_by_user_id, last_used_at, revoked_at, expires_at, created_at)`
- Endpoints (admin):
  - `POST /api/auth/tokens` — mint; returns plaintext once
  - `GET /api/auth/tokens` — list (no plaintext)
  - `DELETE /api/auth/tokens/{id}` — revoke
- Auth flow: `services/auth_service.py:authenticate_access_token` checks for the `wpat_` prefix and dispatches to `authenticate_service_token`, which validates against `ServiceToken.token_hash` and returns the User bound to the token's role (touches `last_used_at`).

### S3 credential discovery — `/api/s3/*`

- `GET /api/s3/buckets` — enumerates Kubernetes Secrets across namespaces with name suffix `-bucket-secret` (created by `Installation/apps/database/garage/garage-env/createBucket.sh`). Returns `[{namespace, secret_name, bucket_name, key_name, endpoint}]`. **No secret values.** Authenticated read.
- `GET /api/s3/buckets/{namespace}/{secret_name}/credentials` — admin-only. Decodes the Secret and returns `{access_key_id, secret_access_key, bucket_name, endpoint, region}`.
- Endpoint resolution: prefers `https://garage-api.<gateway-domain>` derived from the installed Gateway (`httproute_service.get_installed_gateway`); falls back to `http://garage.platform.svc.cluster.local:3900` when no Gateway is found.

### Cluster kubeconfig export

- `GET /api/clusters/{cluster_id}/kubeconfig` — admin-only. Synthesizes a kubeconfig YAML from the stored `api_url` + bearer token with `insecure-skip-tls-verify: true` (matches in-process K8s client config). Returns `application/yaml`.

## Security notes

- `wpat_` tokens are stored as SHA-256 hash; plaintext never persisted.
- Service-token bearer is hashed and compared in `authenticate_service_token`; constant-time via SQL equality + presence check (the hash space makes timing attacks impractical, but the lookup is O(1) by index).
- S3 credentials are returned only over the platform's HTTPS listener and only to admin tokens. They are never written to disk by the MCP server (cached in process memory for 5 min).
- Kubeconfig export grants direct cluster control beyond the platform's RBAC — admin role required at the route level (independent of the global RBAC middleware).
- The MCP S3 client uses `verify=settings.verify_tls`. Garage internal endpoint (`http://...:3900`) is plain HTTP — only safe in-cluster.

## File map

### Backend

| File | Change |
|------|--------|
| `backend/app/models.py` | `+ ServiceToken` table |
| `backend/app/services/auth_service.py` | `+ generate_service_token`, `+ authenticate_service_token`, prefix dispatch in `authenticate_access_token` |
| `backend/app/api/auth.py` | `+ POST/GET/DELETE /api/auth/tokens` (admin) |
| `backend/app/api/clusters.py` | `+ GET /{cluster_id}/kubeconfig` (admin) |
| `backend/app/api/s3.py` | new — `GET /api/s3/buckets`, `GET /api/s3/buckets/{ns}/{secret}/credentials` |
| `backend/app/main.py` | register `s3.router` |

### MCP

| File | Change |
|------|--------|
| `mcp/pyproject.toml` | `+ boto3` dep |
| `mcp/src/waip_mcp/config.py` | `+ WAIP_TOKEN` env |
| `mcp/src/waip_mcp/client.py` | service-token bearer path, no-refresh in token mode, `+ endpoint(method, path)` decorator |
| `mcp/src/waip_mcp/server.py` | register new tool modules |
| `mcp/src/waip_mcp/tools/installations.py` | `+ installations_stream` (SSE consumer) |
| `mcp/src/waip_mcp/tools/clusters.py` | `+ clusters_kubeconfig` |
| `mcp/src/waip_mcp/tools/s3.py` | new — boto3-based S3 tools |
| `mcp/src/waip_mcp/tools/service_tokens.py` | new — token CRUD tools |
| `mcp/src/waip_mcp/tools/common_bs_extras.py` | new — `with_httproute`, `main_ui_route`, `auto_install_all`, `services` |
| `mcp/src/waip_mcp/tools/_generated.py` | new — codegen output (placeholder until first sync run) |
| `mcp/scripts/sync_from_openapi.py` | new — coverage audit + stub generator |
| `mcp/README.md` | docs for `WAIP_TOKEN`, S3 tools, codegen |
| `mcp/docs/AGENT_CONTROL.md` | this document |

## Verification checklist

Run on a real cluster after starting the backend (see `backend/README.md`):

```bash
# 1. mint a token
curl -X POST http://localhost:9000/api/auth/tokens \
  -H "Authorization: Bearer $ADMIN_JWT" -H "Content-Type: application/json" \
  -d '{"name":"audit","role":"admin"}'
# -> { "token": "wpat_...", ... }

export WAIP_TOKEN=wpat_...

# 2. MCP self-check
cd mcp && uv sync && uv run waip-mcp --check

# 3. coverage audit (should be 0 missing once _generated is populated)
WAIP_BASE_URL=http://localhost:9000 uv run python scripts/sync_from_openapi.py
uv run python scripts/sync_from_openapi.py --write

# 4. S3 round-trip from a cluster with Garage installed
#    (via MCP tool calls -- s3_buckets_list, s3_object_upload, s3_object_download)

# 5. SSE install streaming
#    components_install("coworker", reinstall_upgrade=true)
#    installations_stream("coworker", timeout_sec=900)

# 6. kubeconfig
#    clusters_kubeconfig(cluster_id=1, save_to_path="/tmp/wkube")
#    KUBECONFIG=/tmp/wkube kubectl get ns
```
