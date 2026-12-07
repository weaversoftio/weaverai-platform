# Cluster pages

Shows health/resource metrics for the connected Kubernetes cluster and read-only cluster identity info. There is no manual "add cluster" flow — the backend auto-registers the cluster it runs in at startup (`auto_register_cluster`), so these pages are purely observational.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/cluster/overview` | `ClusterOverview` (`pages/Cluster/Overview.tsx`) | Node/pod counts, per-node CPU/memory capacity table, infrastructure component health (Gateway-Fabric, mayastor, MetalLB) |
| `/cluster/management` | `ClusterManagement` (`pages/Cluster/Management.tsx`) | Cluster identity/connection info; also rendered `embedded` (no page chrome) inside the Management page's "Cluster" tab |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Cluster/` |
| Backend router | `clusters.py` (`/api/clusters/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/clusters.py` |

## Key UI flows

- `ClusterOverview` calls `getClusterOverviewSnapshot()` (`GET /api/clusters/current/overview`) on mount and on a manual "Refresh" button; a 404 is treated as "No cluster connected" rather than a generic error.
- Response is normalized client-side (`normalizeOverview`) to coerce missing/loose fields into typed defaults before rendering, since the backend snapshot shape is not strictly guaranteed.
- Three fixed infra groups (Gateway, Storage, Load Balancer) are matched against `infrastructure_components` by hardcoded component name (`Gateway-Fabric`, `mayastor`, `MetalLB`) and shown with a green/yellow/red status pill.
- `ClusterManagement` calls `getCurrentCluster()` (`GET /api/clusters/current`); a 404 renders "No cluster configured" instead of an error, and accepts an `embedded` prop so it can be reused without its own page header/CSS when nested inside `ManagementPage`.

No feature-flag dependency.
