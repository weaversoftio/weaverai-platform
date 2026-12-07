# Backend routers — index

For local dev setup, the mypy/pytest guardrail, model/schema conventions, and
`app/config.py` env vars, see [`backend/README.md`](../../backend/README.md).
This page is only an index of the HTTP surface: which router lives where,
what it's mounted at, and which service modules back it.

Router registration (prefixes, conditional flags) is defined in
[`backend/app/main.py`](../../backend/app/main.py); this table mirrors it.

## Routers

| Router file | Doc | Mounted at | Feature flag |
|---|---|---|---|
| `api/clusters.py` | [routers/clusters.md](routers/clusters.md) | `/api/clusters` | — |
| `api/catalog.py`, `api/installations.py` | [routers/catalog-and-installations.md](routers/catalog-and-installations.md) | `/api/catalog`, `/api/installations` | — |
| `api/components.py`, `api/common_bs_components.py`, `api/gateway_components.py` | [routers/components.md](routers/components.md) | `/api/components`, `/api/common-bs/components`, `/api/gateway/components` | — |
| `api/inference.py`, `api/huggingface.py`, `api/gpu_operator.py`, `api/model_uploads.py` | [routers/inference.md](routers/inference.md) | `/api/inference`, `/api/huggingface`, `/api/gpu-operator`, `/api/model-uploads` | — |
| `api/databases.py` | [routers/databases.md](routers/databases.md) | `/api/databases` | — |
| `api/management.py` | [routers/management.md](routers/management.md) | `/api/management` | — |
| `api/apps_bundle.py` | [routers/apps-bundle.md](routers/apps-bundle.md) | `/api/apps-bundle` | — |
| `api/registry_credentials.py`, `api/s3.py` | [routers/registry-and-s3.md](routers/registry-and-s3.md) | `/api/registry-credentials`, `/api/s3` | — |
| `api/auth.py` | [routers/auth.md](routers/auth.md) | `/api/auth` | — (public; see `docs/architecture/auth-and-rbac.md`) |
| `api/mcp.py`, `api/mcp_proxy.py` | [routers/mcp-integration.md](routers/mcp-integration.md) | `/api/mcp`, `/api/mcp-proxy` | — |
| `api/gateway_models.py` | [routers/gateway-models.md](routers/gateway-models.md) | `/api/gateway/models` | — (admin-only) |
| `api/storage.py` | [routers/storage.md](routers/storage.md) | `/api/storage/*` | — (admin-only) |
| `api/feedback.py` | [routers/feedback.md](routers/feedback.md) | `/api/feedback` | — (submit: any signed-in user incl. viewers via an exact-path exception; list/status: admin-only) |
| `api/skills.py` | [routers/skills.md](routers/skills.md) | `/api/skills` | `SKILLS_FLAG` |
| `api/backups.py`, `api/database_dumps.py`, `api/config_backups.py` | [routers/backups.md](routers/backups.md) | `/api/backups`, `/api/restores`, `/api/database-dumps`, `/api/config-backups` | `BACKUP_FLAG` |
| `api/dev_apps.py` | [routers/dev-apps.md](routers/dev-apps.md) | `/api/dev-apps` | `ENABLE_DEV_MCP` (`enable_dev_mcp` or `enable_dev_mcp_auto_install`) |
| `api/apppilot.py` | [routers/apppilot.md](routers/apppilot.md) | `/api/apppilot` | `APPPILOT_FLAG` |
| `api/release_notes.py` | [routers/release-notes.md](routers/release-notes.md) | `/api/release-notes` | — |
| `api/assistant.py` | [routers/assistant.md](routers/assistant.md) | `/api/assistant` | `ASSISTANT_FLAG` |
| `api/n8n.py` | — no dedicated doc; workflow/execution control proxied to n8n instances, instance-settings sub-routes mirror `skills.py`'s pattern | `/api/n8n` | — |
| `api/security_audit.py` | — no dedicated doc; RBAC/NetworkPolicy/pod-hardening/image-CVE findings for the connected cluster | `/api/security-audit` | — |
| `api/cluster_monitoring.py` | — no dedicated doc; node/pod status for the connected cluster (thin wrapper, distinct from `clusters.py`'s `/current/overview`) | `/api/cluster-monitoring` | — |

A few endpoints live directly on `app` in `main.py` rather than a router:
`GET /` (liveness message), `GET /health`, `GET /api/config` (feature-flag
booleans, publicly readable — see RBAC note below), and `GET /api/auth/config`.

Related doc sets: [`docs/architecture/`](../architecture/overview.md),
[`docs/frontend/`](../frontend/overview.md), [`docs/catalog/`](../catalog/overview.md),
[`docs/mcp/`](../mcp/overview.md) (the `mcp/` **waip-mcp** client server, not to be confused with
`api/mcp.py`'s MCP *Store* — see [routers/mcp-integration.md](routers/mcp-integration.md)),
[`docs/installer/`](../installer/overview.md).

## RBAC at a glance

`authz_middleware` in `main.py` is the single enforcement point for every
request except `/api/auth/*`, `/health`, `/`, and `/api/config`. A `viewer`
role is restricted twice over: only `GET`/`HEAD` methods, **and** only paths
whose prefix is in `main.py`'s `viewer_allowed_prefixes` list. That list
currently covers `/api/clusters`, `/api/components`, `/api/catalog`,
`/api/databases`, `/api/common-bs/components`, `/api/gateway/components`,
`/api/inference`, `/api/huggingface`, `/api/model-uploads`,
`/api/installations`, `/api/gpu-operator`, `/api/mcp`, `/api/mcp-proxy`,
`/api/release-notes`, and `/api/skills`. Every other router — `/api/management`,
`/api/apps-bundle`, `/api/registry-credentials`, `/api/s3`,
`/api/backups`/`/api/restores`, `/api/database-dumps`, `/api/config-backups`,
`/api/dev-apps`, `/api/apppilot`, `/api/assistant`, `/api/n8n`, `/api/security-audit`,
`/api/cluster-monitoring` — is **not viewer-readable**: a viewer gets a 403
even on a plain `GET`, since the path never matches an allowed prefix.
`/api/apppilot` is additionally reachable by the service-token-only
`apppilot` role (see [routers/apppilot.md](routers/apppilot.md)).
Per-route `require_viewer`/`require_admin` dependencies (where present) are
mostly defense in depth on top of this.

## `services/*.py` referenced across routers

| Service | What it does | Used by |
|---|---|---|
| `pipeline_parser.py` | Parses `pipeline.yaml`/`values.yaml`, extracts `vars`/`derived_vars`, substitutes `$VAR`/`${VAR}` templates, resolves the "main UI HTTPRoute" among a component's catalog HTTPRoutes. Pure parsing/string logic — no cluster or subprocess calls. | `pipeline_execution_service.py`, `task_executor.py`, `installation_service.py`, `component_helpers.py`, `component_claim_service.py`, all four component routers |
| `pipeline_executor.py` | Legacy runner that shells out to a component's `install.py`/`uninstall.py` script (env-var based, expects a `backend/components/<name>/` layout). **Not imported anywhere in the current app** — the live install path is `pipeline_execution_service.py` below, which runs the declarative `pipeline.yaml` task list instead of a per-component Python script. Kept here only because it was named in scope; treat it as dead code, not the install engine. | none (unreferenced) |
| `pipeline_execution_service.py` | The real YAML pipeline engine: `execute_pipeline_yaml()` runs a component's `install`/`uninstall` task list end to end (variable merge, values.yaml materialization, chart resolution, per-task dispatch via `task_executor.execute_task`), plus `execute_yaml_file_rollout()` for replaying a single `apply_yaml` task (e.g. re-applying just `httproute.yaml`). | `component_service.py` (re-exports it for back-compat), `mcp_catalog.py`, and transitively the install flow started by `installation_service.py` |
| `task_executor.py` | Executes one pipeline task by type: `ensure_namespace`, `apply_yaml`, `apply_chart` (helm upgrade --install, with stuck-release/PVC-immutability recovery), `rollout`, `get_service_account_token`, `create_service_account`, `create_cluster_role_binding`, `delete_secret`, `delete_release`, `exec_command`, `keycloak_bootstrap`, `keycloak_register_client`. | `pipeline_execution_service.py` |
| `kubectl_runner.py` | Shared `run_kubectl()` helper (writes a temp kubeconfig from cluster api_url/token, shells out to `kubectl`, cleans up). Small and dependency-free to avoid circular imports. | `inference_service.py`, `huggingface_service.py`, `main.py` (dev-mcp bootstrap), `mcp_proxy.py` |
| `cluster_service.py` | Cluster connection test/CRUD support, in-cluster service-account token refresh, the `/current/overview` (+ `/fast`, `/slow`) aggregation of node/pod/namespace metrics and infra component health, and `get_current_cluster_info()` (the everywhere-used "give me api_url+token for the connected cluster" helper). | `clusters.py` and virtually every other router that needs cluster credentials |
| `inference_service.py` | vLLM/llama.cpp deployment lifecycle on Kubernetes: manifest generation (namespace/secret/PVC/deployment/service/HTTPRoute), deploy/update/delete/restart/stop, status polling, pod logs, LiteLLM gateway registration. | `inference.py` |
| `inference_monitoring_service.py` | Discovers serving Deployments that opted in via an inference label (`weaverai.io/type` or `app.kubernetes.io/component`) plus a matching Service, scrapes each ready pod's `/metrics` via the Kubernetes API pod-proxy, and returns health + max context + token TPS + rolling-window latency p95 + KV occupancy + VRAM used/total + performance issues + 7d scalar history. Alert-rule catalog is `GET`/`PUT /api/inference/monitoring/rules`. | `inference.py` (`GET /api/inference/monitoring`) |
| `registry_push.py` | Pushes `docker-archive` image tars to a registry via `skopeo` (async subprocess), with image-reference remapping and YAML registry-host rewriting helpers. | `management.py` (image push), `apps_bundle_service.py` (bundle apply) |
| `infrastructure_variables.py` | Static variable-definition table (defaults/required/validation) for the three built-in **infrastructure** components (Gateway-Fabric, MetalLB, Headlamp) installed via the cluster setup wizard — distinct from the catalog's `pipeline.yaml` vars. | `clusters.py`'s `/infrastructure/components` install path (via `infrastructure_service.py`) |

Other services exist beyond this list (`component_service.py`,
`installation_service.py`, `management_service.py`, `mcp_catalog.py`,
`skill_catalog.py`, `backup_service.py`, `db_dump_service.py`,
`config_backup_service.py`, `gpu_operator_service.py`,
`huggingface_service.py`, `registry_credentials_service.py`,
`openwebui_bridge.py`, `assistant_service.py`, `assistant_tools.py`,
`assistant_tool_domains.py`, `assistant_external_mcp.py`,
`assistant_task_poller.py`, `litellm_client.py`, `n8n_service.py`,
`security_audit_service.py`, `model_upload_service.py`, etc.) — those are
covered in the per-router docs below rather than here (assistant's own
services are covered in [routers/assistant.md](routers/assistant.md)).
