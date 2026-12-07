# Clusters

Cluster connection CRUD, the cluster-overview dashboard aggregation, and the
initial "infrastructure components" (Gateway-Fabric / MetalLB / Headlamp)
install wizard used the first time a cluster is connected.

**Mounted at:** `/api/clusters`

## Code map

- Backend: `backend/app/api/clusters.py`, `backend/app/services/cluster_service.py`, `backend/app/services/infrastructure_service.py`, `backend/app/services/infrastructure_variables.py`, `backend/app/services/httproute_service.py`
- Frontend: `frontend/src/pages/Cluster/` (connection wizard, overview dashboard)
- MCP tool: `mcp/src/waip_mcp/tools/clusters.py`

## Key endpoints

| Method & path | Purpose |
|---|---|
| `GET /api/clusters` | List all cluster rows |
| `GET /api/clusters/current` | Get the currently-connected cluster |
| `GET /api/clusters/current/overview` | Full overview: metrics, resources, components, infra health (single slower call) |
| `GET /api/clusters/current/overview/fast` | DB-only snapshot (no Kubernetes calls) — lets the page render immediately |
| `GET /api/clusters/current/overview/slow` | Kubernetes-backed metrics + infra component health only |
| `POST /api/clusters/test` | Test a candidate api_url/token pair without saving |
| `POST /api/clusters` | Create a cluster row (not yet connected) |
| `PUT /api/clusters/{id}/connect` | Mark one cluster connected, disconnect all others |
| `GET /api/clusters/{id}/kubeconfig` | Export a kubeconfig YAML (admin only, checked explicitly beyond the dependency) |
| `DELETE /api/clusters/{id}` | Delete a cluster row (also deletes all `InfrastructureComponent` rows — not scoped per-cluster) |
| `GET /api/clusters/infrastructure/components` | List Gateway-Fabric/MetalLB/Headlamp with installed status |
| `POST /api/clusters/infrastructure/components/install` | Install selected infrastructure components (marks `wizard_completed` on full success) |
| `POST /api/clusters/mark-wizard-completed` | Manually mark the setup wizard done |
| `GET /api/clusters/infrastructure/{name}/pods/{pod}/logs` | Pod logs for an infrastructure component |
| `GET /api/clusters/gateway/info` | Installed Gateway name/namespace/hostname pattern |
| `GET /api/clusters/headlamp/url`, `PUT /api/clusters/headlamp/hostname` | Headlamp dashboard URL discovery / HTTPRoute hostname update |

## Notes

- **Fast/slow split:** `overview/fast` returns only what's in the DB (component
  rows with `installation_state="completed"`); `overview/slow` does the
  Kubernetes API calls (nodes, pods, infra component pod health for
  Gateway-Fabric/mayastor/MetalLB only). The plain `overview` endpoint runs
  both in one call. All three cap Kubernetes API timeouts via
  `WEAVERAI_CLUSTER_OVERVIEW_K8S_TIMEOUT_SECONDS` (default 1s) so a slow/unreachable
  cluster degrades to partial/zeroed data instead of hanging the page.
- **In-cluster credential refresh:** `cluster_service.get_current_cluster_info()`
  re-reads the mounted ServiceAccount token on every call when the connected
  cluster's `api_url` is the in-cluster API (`https://kubernetes.default.svc`),
  so a token rotated by a pod restart never goes stale in the DB.
- **Infrastructure components vs. the catalog:** the three components here
  (Gateway-Fabric, MetalLB, Headlamp) are a separate, hardcoded variable table
  (`infrastructure_variables.py`) used only by the initial cluster wizard —
  distinct from the `pipeline.yaml`-driven catalog covered in
  [catalog-and-installations.md](catalog-and-installations.md) and
  [components.md](components.md).
- Delete-cluster is destructive across the whole `InfrastructureComponent`
  table (no per-cluster foreign key exists in the schema), not just the
  targeted cluster's components.

## Services

- `cluster_service.py` — connection test, overview aggregation, in-cluster token refresh (see [overview.md](../overview.md) for the shared description).
- `infrastructure_service.py` — status + install logic specifically for the three infrastructure components.
- `infrastructure_variables.py` — the static variable/validation table for those three components.
- `httproute_service.py` — Gateway/HTTPRoute discovery helpers (`get_installed_gateway`, hostname generation).

## Auth / RBAC

Most endpoints use `require_viewer`/`require_admin` (read vs. write). Two
exceptions checked explicitly inline: `GET /{id}/kubeconfig` requires
`role == "admin"` (kubeconfig grants direct cluster control) even though it's
a GET. `/api/clusters` is in the middleware's `viewer_allowed_prefixes`, so
viewers get read access to everything except the kubeconfig export and the
admin-gated POST/PUT/DELETE routes.
