# AppPilot

Lifecycle-only MCP for custom apps (`Installation/apps/custom/`). Lives
**alongside** [`dev-mcp`](sdlc.md) — use AppPilot when the agent should only
create / update / build / deploy / delete custom apps; use `dev-mcp` for the
full power-user surface (bash, S3, registry, Gitea review).

| Piece | Location |
|---|---|
| Server source | [`Installation/apps/sdlc/apppilot/`](../../Installation/apps/sdlc/apppilot/) |
| MCP Store packaging | [`Installation/apps/mcp/apppilot/`](../../Installation/apps/mcp/apppilot/) |
| Backend API | [`docs/backend/routers/apppilot.md`](../backend/routers/apppilot.md) |

## Least privilege

| Token | Role | Where | Can call |
|---|---|---|---|
| Pod `WAIP_TOKEN` | `apppilot` | Secret `apppilot-secrets` in `mcps` | `/api/apppilot/*` only |
| Client connection token | `admin` | Pasted into Open WebUI or a local MCP client | mcp-proxy → AppPilot tools |

Users never paste the pod token into Open WebUI or a laptop. See the packaging
[README](../../Installation/apps/mcp/apppilot/README.md) for the full admin
install runbook (enable `APPPILOT_FLAG`, mint token, Gitea user, Secret,
publish, install). There is **no** startup auto-bootstrap in v1.

## Tools

`app_create`, `app_list`, `app_status`, `app_logs`, `app_deploy`, `app_build`,
`app_delete`, `ci_status`, `ci_logs`, `ci_run_watch`, plus workspace
`list_files` / `read_file` / `write_file` / `edit_file` / `commit_and_push`.

Update = edit files + `commit_and_push` (triggers CI build+deploy).

## Client connection

### Open WebUI

1. Install AppPilot (MCP Store).
2. Mint an **admin** connection `wpat_` (Connection tab or
   `POST /api/auth/tokens` with `role: "admin"`).
3. OWUI → Admin → Settings → Integrations → MCP (Streamable HTTP):
   - **URL:** `https://<platform-host>/api/mcp-proxy/app-pilot/mcp`
   - **Auth:** Bearer `wpat_…`
4. Enable tools; Native function calling.

### Local MCP clients (IDE / desktop / CLI)

Same URL + Bearer in the client's MCP config. The MCP Store Connection tab builds setup snippets for the supported clients.

## See also

- [Installation/apps/mcp/apppilot/README.md](../../Installation/apps/mcp/apppilot/README.md)
- [Installation/apps/sdlc/apppilot/README.md](../../Installation/apps/sdlc/apppilot/README.md)
- [mcp-store.md](mcp-store.md) — MCP Store category overview
- [sdlc.md](sdlc.md) — `dev-mcp` (power-user sibling)
