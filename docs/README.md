# WeaverAI Platform — Documentation Index

This is the map of every doc under `docs/`. Operators installing WeaverAI on their own cluster should start with the installer docs and the catalog; contributors will want the architecture, backend, frontend and MCP references.

If you're reading this rendered as a live, searchable site rather than as a markdown file in the repo, you're looking at the `platform-docs` catalog component ([`Installation/apps/documentation/platform-docs/README.md`](../Installation/apps/documentation/platform-docs/README.md)) — a static build of this exact `docs/` tree. See [catalog/documentation.md](catalog/documentation.md) for how it's installed/rebuilt.

## Start here

| If you need to... | Read |
|---|---|
| Install the platform on a cluster | [installer/overview.md](installer/overview.md) → [`Installation/INSTALLATION_USER_MANUAL.md`](../Installation/INSTALLATION_USER_MANUAL.md) |
| Use the Model Gallery (end users) | [guides/using-model-gallery.md](guides/using-model-gallery.md) |
| Set up SSO for catalog apps | [oauth-sso-setup.md](oauth-sso-setup.md) |
| Get the big picture (how the pieces fit together) | [architecture/overview.md](architecture/overview.md) |
| Understand auth, RBAC, and who can do what | [architecture/auth-and-rbac.md](architecture/auth-and-rbac.md) |
| Look up what a feature flag does | [architecture/feature-flags.md](architecture/feature-flags.md) |
| Serving-metrics history (what is stored for sparklines; SLO design) | [architecture/inference-metrics-history.md](architecture/inference-metrics-history.md) |
| Serving Monitoring page (cards, alert rules) / Model Gallery (how-to + technical reference) | [frontend/pages/monitoring.md](frontend/pages/monitoring.md) / [guides/using-model-gallery.md](guides/using-model-gallery.md) (how-to) · [frontend/pages/model-gallery.md](frontend/pages/model-gallery.md) (reference) |
| Share a GPU (MIG → time-slicing) or pin a workload to a specific physical GPU | [architecture/gpu-pinning.md](architecture/gpu-pinning.md) |
| Understand a specific backend API router | [backend/overview.md](backend/overview.md) → e.g. [backend/routers/clusters.md](backend/routers/clusters.md) |
| Understand a specific frontend page/route | [frontend/overview.md](frontend/overview.md) → e.g. [frontend/pages/cluster.md](frontend/pages/cluster.md) |
| Use or extend the MCP server for agents | `mcp/README.md`, [mcp/tool-domains.md](mcp/tool-domains.md) |
| Add or look up an installable catalog component | [catalog/overview.md](catalog/overview.md) → e.g. [catalog/chat.md](catalog/chat.md) |

## Full index

### `architecture/` — cross-cutting concerns

_For contributors and operators who want to understand how the system fits together._

- [overview.md](architecture/overview.md) — system diagram, layer → doc map, "how to find where a feature lives" recipe
- [auth-and-rbac.md](architecture/auth-and-rbac.md) — JWT/OIDC vs local opaque tokens, service tokens, RBAC middleware
- [feature-flags.md](architecture/feature-flags.md) — every feature flag in one table
- [inference-metrics-history.md](architecture/inference-metrics-history.md) — SQLite sample history for card sparklines; histogram-merge SLO design (not implemented)
- [gpu-pinning.md](architecture/gpu-pinning.md) — MIG → time-slicing node setup, then pinning a Deployment to a specific physical GPU with a CDI annotation

### `backend/` — FastAPI routers (`backend/app/api/*.py`)

_API reference for contributors and for anyone scripting against the REST API._

- [overview.md](backend/overview.md) — router index + services layer map
- [routers/clusters.md](backend/routers/clusters.md)
- [routers/catalog-and-installations.md](backend/routers/catalog-and-installations.md) — pipeline.yaml schema, install engine
- [routers/components.md](backend/routers/components.md) — generic/common-bs/gateway catalog surfaces
- [routers/databases.md](backend/routers/databases.md)
- [routers/inference.md](backend/routers/inference.md) — model deploy, HuggingFace, direct-to-S3 model upload, GPU Operator
- [routers/management.md](backend/routers/management.md) — admin console (users/files/images/registries)
- [routers/apps-bundle.md](backend/routers/apps-bundle.md) — upload/apply an Apps Bundle archive
- [routers/registry-and-s3.md](backend/routers/registry-and-s3.md)
- [routers/auth.md](backend/routers/auth.md) — endpoint reference (see architecture/auth-and-rbac.md for the flow)
- [routers/mcp-integration.md](backend/routers/mcp-integration.md) — the backend's MCP **Store** (not the `mcp/` agent server)
- [routers/gateway-models.md](backend/routers/gateway-models.md) — admin-only add/edit/delete/test of LiteLLM gateway models, provider catalog
- [routers/storage.md](backend/routers/storage.md) — admin-only list/delete of app data volumes (PVCs) kept after an uninstall
- [routers/feedback.md](backend/routers/feedback.md) — in-app user feedback: any signed-in user submits, admin-only list and status, optional email notification
- [routers/skills.md](backend/routers/skills.md) — Agent Skills store and marketplace (feature-flagged)
- [routers/assistant.md](backend/routers/assistant.md) — Platform Assistant: conversations, approval-gated tool calls, custom endpoints, Stop (feature-flagged)
- [routers/backups.md](backend/routers/backups.md) — Velero app backups + DB dumps (feature-flagged)
- [routers/dev-apps.md](backend/routers/dev-apps.md) — dev-mcp scaffolding endpoint (feature-flagged)
- [routers/apppilot.md](backend/routers/apppilot.md) — AppPilot scoped custom-app lifecycle API (feature-flagged)
- [routers/release-notes.md](backend/routers/release-notes.md)
- `n8n.py`, `security_audit.py`, `cluster_monitoring.py` — always-on routers (no feature flag), covered by index rows in [backend/overview.md](backend/overview.md); no dedicated page

### `guides/` — how-tos

_Task-oriented guides for platform users and administrators._

- [using-model-gallery.md](guides/using-model-gallery.md) — Model Gallery user guide (includes flow diagram)

### `frontend/` — React pages (`frontend/src/pages/`)

_UI reference: what each page does and which APIs it calls._

- [overview.md](frontend/overview.md) — routing table, shared components, API client conventions
- [pages/cluster.md](frontend/pages/cluster.md)
- [pages/services.md](frontend/pages/services.md) — the `common-bs` catalog
- [pages/databases.md](frontend/pages/databases.md)
- [pages/categories.md](frontend/pages/categories.md) — the one generic implementation serving every catalog category
- [pages/inference.md](frontend/pages/inference.md)
- [pages/monitoring.md](frontend/pages/monitoring.md) — Serving Monitoring: label-opt-in cards, look-back, acknowledgeable alerts, admin alert rules + SMTP
- [pages/model-gallery.md](frontend/pages/model-gallery.md) — technical gallery reference (Jobs/images/APIs); how-to: [guides/using-model-gallery.md](guides/using-model-gallery.md)
- [pages/apps.md](frontend/pages/apps.md) — apps-bundle import/export (`/apps/overview`, gated behind the `apps_section_flag` UX flag)
- [pages/skills.md](frontend/pages/skills.md) — feature-flagged
- [pages/assistant.md](frontend/pages/assistant.md) — Platform Assistant floating chat + `/assistant/settings` (General/custom-endpoint, Tool Domains, Skills, Tasks, n8n tabs), feature-flagged
- [pages/management.md](frontend/pages/management.md)
- [pages/release-notes.md](frontend/pages/release-notes.md)
- [pages/auth.md](frontend/pages/auth.md) — Keycloak OIDC vs local login

### `mcp/` — the agent-facing MCP server (`mcp/src/waip_mcp/`)

_For anyone driving the platform from an AI agent or extending the MCP tools._

- [overview.md](mcp/overview.md) — pointer to `mcp/README.md` / `mcp/docs/AGENT_CONTROL.md`; disambiguates from `dev-mcp`
- [tool-domains.md](mcp/tool-domains.md) — tool file → backend router mapping, with coverage gaps flagged

### `catalog/` — the installable component catalog (`Installation/`)

_For operators choosing and installing components, and contributors adding new ones._

- [overview.md](catalog/overview.md) — pipeline.yaml/category.yaml schema, install flow
- [ui-monitoring.md](catalog/ui-monitoring.md) — headlamp, langfuse, zot
- [chat.md](catalog/chat.md) — open-webui, open-terminal, weaverai-memory-fabric
- [weaverai-memory-fabric.md](catalog/weaverai-memory-fabric.md) — Memory Fabric panel + proxy (replaces legacy `agent-memory`)
- [open-terminal.md](catalog/open-terminal.md) — Open Terminal orchestrator + Open WebUI Integration
- [code.md](catalog/code.md) — gitea, code-server
- [automation.md](catalog/automation.md) — coworker, flowise, n8n
- [documentation.md](catalog/documentation.md) — dcs
- [database.md](catalog/database.md) — garage, percona-operator, percona-postgres, qdrant, redis, velero, wrenai
- [gateway.md](catalog/gateway.md) — litellm
- [sdlc.md](catalog/sdlc.md) — openshell, nyxus, dev-mcp, apppilot
- [security.md](catalog/security.md) — trivy-operator image scanning, security audit and SBOM
- [mcp-store.md](catalog/mcp-store.md) — the `mcp` catalog category (example-echo, app-pilot, openshell-mcp) — not the `mcp/` server, not `dev-mcp`
- [apppilot.md](catalog/apppilot.md) — AppPilot lifecycle MCP for custom apps (scoped token)
- [gpu-operator.md](catalog/gpu-operator.md) — standalone, no category.yaml
- [core-bundles.md](catalog/core-bundles.md) — `Installation/core/` (gateway, keycloak, lvmlocalpv, mayastore, metalb, registry, weaverai chart)
- [shared-templates.md](catalog/shared-templates.md) — `_shared/` chart templates + bundled seed Skills

### `installer/` — deploying the platform itself

_For operators installing WeaverAI on their own Kubernetes cluster._

- [overview.md](installer/overview.md) — pointer index to the install manual and bundle scripts

### Standalone feature docs

_Operator-facing setup notes for specific features._

- [garage-backup-system.md](garage-backup-system.md) — how Garage provides S3 storage (buckets, `garage-credentials` Secret) for backups, dumps and Velero
- [oauth-sso-setup.md](oauth-sso-setup.md) — Keycloak OIDC setup for Open WebUI / LiteLLM / Langfuse / Gitea (and an oauth2-proxy option for n8n / Flowise)
