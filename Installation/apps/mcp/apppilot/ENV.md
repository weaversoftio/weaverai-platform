# AppPilot MCP — environment variables

Credentials and connection fields must come from a Secret / publish `env`. Do not bake them into images or commit real values.

## Required

| Variable | Secret? | Description |
|----------|---------|-------------|
| `WAIP_TOKEN` | **Yes** | Platform service token with role `apppilot` (`wpat_…`). Must **not** be an admin token. Used by the pod (and CI secrets AppPilot writes) to call `/api/apppilot/*` only. |
| `GITEA_USER` | Plain env OK | Gitea username that owns (or can push to) org `apps`. Prefer a dedicated `apppilot` user — not the site admin. |
| `GITEA_PASSWORD` | **Yes** | Password for that user. Used only to mint per-session PATs with scope `write:repository`. |
| `GITEA_URL` | Plain env | In-cluster Gitea API base, e.g. `http://gitea-http.platform.svc:3000`. |
| `WAIP_BASE_URL` | Plain env | In-cluster platform backend, e.g. `http://weaverai-platform-backend.platform.svc:9000`. |
| `PLATFORM_BASE_DOMAIN` | Plain env | Gateway-reachable domain used for default `HTTPROUTE_HOSTNAME` (e.g. `192.0.2.10.nip.io`). |

## Recommended for CI builds

| Variable | Secret? | Description |
|----------|---------|-------------|
| `REGISTRY_USERNAME` | **Yes** | Registry user for kaniko push; written into each new app repo as Actions secrets. |
| `REGISTRY_PASSWORD` | **Yes** | Matching registry password. |

## Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `GITEA_ORG` | `apps` | Org that already exists; AppPilot does not create orgs. |
| `WORKSPACE_ROOT` | `/workspace` | Per-project checkout root inside the pod. |
| `GIT_AUTHOR_NAME` | `apppilot` | Commit author name |
| `GIT_AUTHOR_EMAIL` | `apppilot@weaverai.local` | Commit author email |

## Auth model

- **Inbound (to MCP):** none on the pod — clients use platform mcp-proxy + an **admin** connection `wpat_` (mcp-proxy POST is admin-only).
- **Outbound (to platform):** Bearer `WAIP_TOKEN` with role `apppilot` → `/api/apppilot/*` only.
- **Outbound (to Gitea):** per-session PAT minted from `GITEA_USER`/`GITEA_PASSWORD`, scopes `write:repository` + `write:organization` (org-repo create requires both on this Gitea).

## Endpoints (HTTP mode)

| Path | Purpose |
|------|---------|
| `/mcp` | MCP Streamable HTTP |
