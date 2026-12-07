# Architecture Overview

WeaverAI Platform is a Kubernetes infrastructure management UI: users connect a cluster, then install and operate a catalog of components — chat apps, databases, inference/GPU workloads, gateways, and developer tooling — through a YAML-driven install pipeline backed by a Helm chart catalog. A FastAPI backend owns cluster state and shells out to `kubectl`/`helm`/`skopeo`; a React frontend drives it over a REST API; and the same REST API is exposed to AI agents through a bundled MCP server.

## Code map

| Layer | Entry point | Detailed docs |
|---|---|---|
| Backend | `backend/app/main.py` | `docs/backend/overview.md` |
| Frontend | `frontend/src/App.tsx` | `docs/frontend/overview.md` |
| MCP server | `mcp/src/waip_mcp/server.py` | `docs/mcp/overview.md` |
| Component catalog | `Installation/apps/` | `docs/catalog/overview.md` |

## Request flow

Two independent client paths reach the same backend REST API:

```
Human user
   │
   ▼
Frontend (React 18 + Vite, frontend/src/)
   │  /api/* (proxied to :9000 by vite.config.js)
   ▼
Backend (FastAPI, backend/app/main.py)
   │  kubectl / helm / skopeo shell-outs (backend/app/services/kubectl_runner.py, task_executor.py)
   ▼
Kubernetes cluster (the one the platform runs in, or a connected remote cluster)

Agent (any MCP client)
   │
   ▼
MCP server (mcp/src/waip_mcp/server.py, stdio)
   │  same /api/* REST surface, Bearer wpat_... service token
   ▼
Backend (FastAPI, backend/app/main.py)
```

The backend is the single point of contact with the cluster: neither the frontend nor the MCP server ever calls `kubectl`/`helm` directly. The MCP server is a thin wrapper — `mcp/src/waip_mcp/tools/*.py` map roughly 1:1 to backend routers in `backend/app/api/`, and `mcp/src/waip_mcp/tools/_generated.py` is mechanically regenerated from the backend's own OpenAPI schema (`mcp/scripts/sync_from_openapi.py`).

Install flow specifically (frontend form or MCP `components_install` → backend validation → `Installation/apps/<category>/<component>/pipeline.yaml` → `pipeline_executor` → `task_executor` → `kubectl`/`helm`/`skopeo`) is described in more depth in `docs/backend/overview.md`.

## How to find where a feature lives

A 3-step recipe for tracing a feature from the UI down to its backend and agent surface:

1. **Frontend**: grep `frontend/src/pages/` for the feature name or its page title (e.g. `grep -ri "skills" frontend/src/pages -l`) to find the page component and see which `services/api.js` calls it makes.
2. **Backend**: match the API paths from step 1 to a router file in `backend/app/api/` (e.g. `/api/skills` → `backend/app/api/skills.py`), then follow its imports into `backend/app/services/` for the actual business logic.
3. **MCP**: match the same REST path to a tool file in `mcp/src/waip_mcp/tools/` (e.g. `backend/app/api/skills.py` → `mcp/src/waip_mcp/tools/skills.py`), or check `mcp/src/waip_mcp/tools/_generated.py` if the endpoint has no hand-written wrapper yet.

## See also

- `docs/architecture/feature-flags.md` — every backend feature flag, what it gates, and how it's wired.
- `docs/architecture/auth-and-rbac.md` — auth flow shared by the frontend, MCP server, and backend.
- `docs/architecture/inference-metrics-history.md` — SQLite sample history for Serving Monitoring sparklines (histogram-merge SLO still design-only). Live cards are opt-in by Deployment label — see [backend inference.md](../backend/routers/inference.md).
- `docs/architecture/gpu-pinning.md` — migrating a node from MIG to time-slicing so one card can host mixed-size models, then pinning each Deployment to a specific physical GPU with a CDI annotation (time-slicing alone gives no placement guarantee).
- `docs/backend/overview.md`, `docs/frontend/overview.md`, `docs/mcp/overview.md`, `docs/catalog/overview.md` — per-layer detail.
