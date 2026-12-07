# Chat (`Installation/apps/chat/`)

Manage chat-oriented components for your cluster (`category.yaml`).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `open-webui` | Self-hosted, extensible chat web UI for various LLM runners. | yes | `HTTPROUTE_HOSTNAME`, `GATEWAY_SCHEME`, `WEBUI_SECRET_KEY`, `KEYCLOAK_AUTH_HOSTNAME`/`KEYCLOAK_REALM`/`OAUTH_CLIENT_ID`/`OAUTH_CLIENT_SECRET` (optional OIDC SSO) | [pipeline.yaml](../../Installation/apps/chat/open-webui/pipeline.yaml), [README.md](../../Installation/apps/chat/open-webui/README.md) |
| `open-terminal` | Open WebUI "terminals" orchestrator — provisions per-user sandbox terminal pods AI agents can run commands in; connects into an existing Open WebUI as an Integration. | no | `RELEASE_NAME`, `NAMESPACE`, `TERMINALS_API_KEY`, `OPEN_WEBUI_NAMESPACE`/`OPEN_WEBUI_RELEASE` (optional auto-connect) | [open-terminal.md](open-terminal.md), [open-terminal.yaml](../../Installation/apps/chat/open-terminal/open-terminal.yaml), [pipeline.yaml](../../Installation/apps/chat/open-terminal/pipeline.yaml) |
| `weaverai-memory-fabric` | WeaverAI Memory Fabric panel + OpenAI/Anthropic-compatible proxy (memory-core internal). Team-shared agent memory, skills, wiki, and code graph. Replaces the former `agent-memory` release. | yes | `LLM_*`, `SSO_*`, `IMAGE_*`, hostnames | [README.md](../../Installation/apps/chat/weaverai-memory-fabric/README.md), [weaverai-memory-fabric.md](weaverai-memory-fabric.md) |

## Notes

- Open WebUI's install pipeline includes a `keycloak_register_client` step
  and an `exec_command` step that wires up Keycloak OIDC SSO
  (`WEBUI_AUTH`, `OPENID_PROVIDER_URL`, `OAUTH_*` env vars) when the OIDC
  vars are filled in; per its README, leaving the OIDC fields empty keeps
  the built-in login form only, and partial OIDC config is rejected.
- Delivery of Agent Skills to Open WebUI (a separate, backend-side
  integration — not a catalog component) is documented in
  [backend/routers/skills.md](../backend/routers/skills.md), not here.

## See also

- [Installation/apps/chat/open-webui/README.md](../../Installation/apps/chat/open-webui/README.md) — chart/image versions, bundled image, install variables.
- [overview.md](overview.md) for the pipeline/category schema and install flow.
