# Inference pages

GPU-backed model serving: GPU Operator install/status, HuggingFace model downloads, vLLM/llama.cpp/whisper deployments, and the LiteLLM gateway UI. Labeled "Serving" in the sidebar.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/inference/overview` | `InferenceOverview` | GPU Operator status/install + Gateway (LiteLLM) component status/install, side by side |
| `/inference/monitoring` | `InferenceMonitoring` | Live cards, shared look-back, headline for that window. Issues on card **Problems** (admin Acknowledge). See [monitoring.md](monitoring.md) |
| `/inference/models` | `InferenceModels` | Deployments plus **Gallery imports** (`ModelImportsPanel`: cancel / retry / dismiss). `/inference/activity` redirects here. |
| `/inference/models/deploy` | `InferenceDeployModelPage` | Wraps `DeployModelModal` in `embedded` mode as a full page; can be prefilled via router `location.state.prefill` (e.g. from picking a downloaded model on the Models page) |
| `/inference/huggingface` | `InferenceHuggingFacePage` (`pages/Inference/HuggingFace.tsx`) | Start/monitor HuggingFace model downloads into PVCs (`weaverai-hf-<slug>` naming convention), stop/delete jobs |
| `/inference/upload-model` | `InferenceUploadModelPage` | Legacy Garage/`weaverai-backups` upload (presign/multipart) → PVC/hostPath — hidden from sidebar; prefer Model Gallery upload ([model-gallery.md](model-gallery.md)) |
| `/inference/model-gallery` | `ModelGalleryPage` | Stage weights on GPU nodes: browse, verify, disk capacity, deploy |
| `/inference/model-gallery/upload` | `GalleryUploadPage` | Archive contract + verified upload (not a modal) |
| `/inference/model-gallery/deploy` | `GalleryDeployPage` | Profile-based vLLM deploy with physical GPU pinning and Advanced mode |
| `/inference/models/:name/logs` | `DeploymentLogsPage` | Full-page logs with follow, filter, copy, download |
| `/inference/gpu-operator` | `InferenceGpuOperator` | GPU Operator detail: pod status, discovered GPU resources (`nvidia.com/gpu`, `amd.com/gpu`, MIG slices), polls every 10s |
| `/inference/:componentName` | `GatewayUI` | Fullscreen iframe to a gateway component's UI — special-cases `litellm` to append `/ui/` (LiteLLM's web UI lives off-root; root is API docs) |

Sidebar visibility: Overview and Monitoring are always listed. Models/HuggingFace/Operator links only show once the GPU Operator is installed (`gpuOperatorInstalled`); the LiteLLM link (labeled "LiteLLM", not "Gateway") only shows once `litellm` is installed (`litellmInstalled`). `Layout.tsx` classifies inference iframe-gateway routes with an explicit page-segment set (`overview`, `models`, `huggingface`, `upload-model`, `gpu-operator`, `monitoring`, `model-gallery`) so those pages are not put in the fullscreen iframe shell.

litellm's catalog files (`values.yaml`, `httproute.yaml`, `pipeline.yaml`) are browsable/editable like any other app via Management > Files, under the "Gateway" category section — `management_service.list_all_components()` includes `Installation/apps/gateway/` components alongside the normal category dirs.

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Inference/` |
| Backend router | `inference.py` (`/api/inference/*` — deployments), `gpu_operator.py` (`/api/gpu-operator/*`), `gateway_components.py` (`/api/gateway/components/*`), `huggingface.py` (`/api/huggingface/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/inference.py`, `gpu_operator.py`, `huggingface.py` |

## Key UI flows

- **GPU Operator / Gateway install**: `InferenceOverview` uses `InstallConfirmModal` for the Gateway (catalog `gateway`) install path; GPU Operator has its own dedicated install/uninstall calls (`installGpuOperator`/`uninstallGpuOperator`) rather than going through the generic catalog factory.
- **Deploy a model**: `InferenceDeployModelPage`/`DeployModelModal` build a vLLM, llama.cpp, or whisper deployment spec (vLLM flags in `vllmModelConfigFlags.ts`), optionally reusing a HuggingFace-downloaded PVC (`getHuggingFaceModels`) or cluster/local storage, then calls the inference deploy endpoint. The whisper runtime skips the PVC/prefill picker entirely (it isn't backed by the HuggingFace-download PVC flow) — `model_name` is just a free-typed HF repo id. Local model source is supported for whisper too: unlike vLLM/llama.cpp (where `local_model_path` holds arbitrary model files and `model_name` is a filename/dir under it), for whisper `local_model_path` must point at a directory already in HF hub cache layout, and `model_name` stays the exact HF repo id expected to already be cached there — the local-fields labels/placeholders in `DeployModelModal` switch based on `inference_runtime` to reflect this.
- **Live status**: `InferenceModels` polls per-deployment status (`getInferenceDeploymentStatus`) into a `liveStatus` map layered on top of the base `deployments` list. Status badges use container Ready (`Starting (loading)` until ready); the Pods column uses container ready counts; the GPU column shows pin index and process VRAM used/total (or reserved %). Create External Access uses a hostname modal (`createInferenceHttpRoute` with optional body); Edit deployment can create/update the same route. Route failures after deploy surface via `external_access_error`. A **Gallery imports** panel (`ModelImportsPanel`) lists in-progress / failed / recent archive imports with cancel, retry, and dismiss. Logs open `/inference/models/:name/logs` (follow, filter, copy, download) instead of a popup; destructive actions use `useConfirm()`.
- **Serving monitoring**: `InferenceMonitoring` polls `getInferenceMonitoring()` every 5s without overlapping requests, keeps the last successful snapshot on a transient error, and pauses after 3 failures. Cards are **opt-in by label** (`weaverai.io/type=inference` or `app.kubernetes.io/component=inference` plus a matching Service), not guessed from the image. Each card: Kubernetes **Ready** badge, **Problems**, **Response time**, **Success**, **Waiting in line**, **Token/Sec** (+ **Reading speed** on generate models), **Memory for conversations**, **GPU VRAM** (full used/total MiB), an **Activity log**, and a look-back chip row (**Now** / 6h / 1d / 2d / 5d / 7d / **Custom**) that overlays 7-day SQLite samples. Issues show on each card **Problems** row. A per-browser model filter and an admin **Alert rules** dialog (per-model rule picks, shared thresholds, alert email via `SMTP_HOST`). p95 is a ~60s live window, not an SLO. Full detail: [monitoring.md](monitoring.md); scrape algorithm and YAML label example: [backend inference.md](../../backend/routers/inference.md).
- **Gateway models (Add model wizard)**: `GatewayModelsPanel` lists gateway models (via `/api/gateway/models`) with limits and, for admins, an **Add model** button, plus Edit and Delete row actions (delete confirms). `GatewayModelModal` is a four-step wizard (Provider, Model with a custom-id option, Name and credentials driven by the provider catalog, optional Limits) with a **Test connection** button on the last step; Edit reuses the name/credentials/limits steps with provider and model fixed, and a blank secret keeps the stored key. The key field is cleared when the modal closes. Limits can be changed but not cleared on edit; delete and re-add instead. API: [gateway-models.md](../../backend/routers/gateway-models.md).
- **HuggingFace downloads**: `InferenceHuggingFacePage` starts a download job (`startHuggingFaceDownload`), lists/polls jobs (`getHuggingFaceJobs`/logs), and can stop or delete a job and its PVC.
- **GPU visibility**: `InferenceGpuOperator` polls `getGpuOperatorStatus` + `getGpuResources` every 10s (`POLL_INTERVAL`) to show live pod and GPU-resource-slice counts.
- **Model Gallery**: user how-to in [using-model-gallery.md](../../guides/using-model-gallery.md); technical lifecycle in [model-gallery.md](model-gallery.md).

No feature-flag dependency (GPU Operator / Gateway installed-state gates sidebar links, not the routes themselves — the pages are reachable by direct URL either way).
