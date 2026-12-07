# AppPilot (WeaverAI MCP Store)

Lifecycle-only MCP for **custom apps** under `Installation/apps/custom/` —
create, update, build (CI), deploy, and delete. Lives **alongside** `dev-mcp`
(power-user surface with bash/S3/registry); AppPilot uses a scoped
`apppilot`-role platform token that can call **only** `/api/apppilot/*`.

| Piece | Location |
|-------|----------|
| MCP server source / image | [`Installation/apps/sdlc/apppilot/`](../../sdlc/apppilot/) |
| This packaging | `Installation/apps/mcp/apppilot/` |
| Platform API | `backend/app/api/apppilot.py` (gated by `APPPILOT_FLAG`) |
| Platform MCP client (`waip-mcp`) | Repo-root `mcp/` — **unrelated** |

```
Open WebUI / any MCP client
   |  Bearer admin wpat_  (client connection token)
   v
WeaverAI /api/mcp-proxy/app-pilot/mcp
   v
Service app-pilot.mcps.svc:8080 → /mcp
   |  WAIP_TOKEN = apppilot-role wpat_  (pod secret)
   v
/api/apppilot/*  →  custom apps only
```

## Prerequisites

1. Platform backend with `APPPILOT_FLAG=true` (redeploy / `kubectl set env` if needed)
2. Connected cluster + catalog root writable
3. Gitea with org **`apps` already created** (AppPilot does not create orgs)
4. Dedicated Gitea user `apppilot` that is an **owner of org `apps`** (not site admin)
5. Image built/pushed, e.g. `weaverai-registry.local/weaverai/apppilot:0.1.0`  
   (`cd Installation/apps/sdlc/apppilot && IMAGE=... ./build.sh`)
6. Open WebUI ≥ 0.6.31 (Streamable HTTP MCP) if connecting from OWUI

## Admin install runbook (no auto-bootstrap)

### 1. Enable the API

```bash
kubectl -n platform set env deploy/weaverai-platform-backend APPPILOT_FLAG=true
# or set APPPILOT_FLAG: "true" in backend/deploy/values.yaml and helm upgrade
```

### 2. Mint the pod service token (role=apppilot)

```bash
curl -sS -X POST "$WAIP_BASE_URL/api/auth/tokens" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"apppilot-pod","role":"apppilot"}'
# → { "token": "wpat_…", ... }  — copy once; plaintext is not stored again
```

Verify least privilege (expect 403):

```bash
curl -sS -o /dev/null -w "%{http_code}\n" \
  -H "Authorization: Bearer $APPPILOT_TOKEN" \
  "$WAIP_BASE_URL/api/components"
# 403
```

### 3. Create the Gitea user + org membership

In Gitea admin UI (or API): create user `apppilot`, ensure org `apps` exists,
add `apppilot` as an org owner. Do **not** grant site-admin.

### 4. Apply the Secret

Copy [`secret.example.yaml`](./secret.example.yaml), fill `WAIP_TOKEN`,
`GITEA_PASSWORD`, registry creds, then:

```bash
kubectl apply -f apppilot-secrets.yaml
```

### 5. Publish + install

Edit [`publish-manifest.example.json`](./publish-manifest.example.json): set
`PLATFORM_BASE_DOMAIN` and image tag, then:

```bash
curl -sS -X POST "$WAIP_BASE_URL/api/mcp/publish" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d @Installation/apps/mcp/apppilot/publish-manifest.example.json

curl -sS -X POST "$WAIP_BASE_URL/api/mcp/app-pilot/install" \
  -H "Authorization: Bearer $ADMIN_TOKEN"
```

Or MCP Store UI → **Publish MCP → Import JSON** → install.

Include the full `env` block on every republish — reinstall renders the
deployment entirely from the new manifest (same rule as `dev-mcp`).

## Connecting clients

### Two tokens (do not confuse them)

| Token | Where | Role | Purpose |
|-------|-------|------|---------|
| Pod `WAIP_TOKEN` | Secret `apppilot-secrets` | `apppilot` | Pod → `/api/apppilot/*` |
| Client connection token | Pasted into Open WebUI or a local MCP client | `admin` | Client → mcp-proxy |

Users **never** paste the pod `apppilot` token into OWUI or a laptop.

### Open WebUI

1. Mint an **admin** connection token — Management API / MCP Store → AppPilot → **Connection** tab
2. OWUI → **Admin → Settings → Integrations → MCP (Streamable HTTP)**
3. **URL:** `https://<platform-host>/api/mcp-proxy/app-pilot/mcp`
4. **Auth:** Bearer `wpat_…` (admin connection token)
5. Enable tools; Native function calling on a capable model

### Local MCP clients (IDE / desktop / CLI)

Same URL + Bearer. The MCP Store Connection tab builds setup snippets for the supported clients. A typical JSON client config:

```json
{
  "mcpServers": {
    "app-pilot": {
      "url": "https://<platform-host>/api/mcp-proxy/app-pilot/mcp",
      "headers": { "Authorization": "Bearer wpat_..." }
    }
  }
}
```

## Tools (lifecycle only)

`app_create`, `app_list`, `app_status`, `app_logs`, `app_deploy`, `app_build`,
`app_delete`, `ci_status`, `ci_logs`, `ci_run_watch`, plus workspace
`list_files` / `read_file` / `write_file` / `edit_file` / `commit_and_push`.

**Not included** (use `dev-mcp`): `run_bash`, S3, registry browse/delete, Gitea PR/issue review.

## Environment variables

See [ENV.md](./ENV.md).

## Source / tests / image build

See [`Installation/apps/sdlc/apppilot/README.md`](../../sdlc/apppilot/README.md).
