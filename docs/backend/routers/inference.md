# Inference

Model-serving deployments (vLLM / llama.cpp / whisper) on Kubernetes, Hugging Face model
download/discovery to back them with weights, a direct-to-S3 upload path for
model weights too large/slow for a HF pull, and NVIDIA GPU Operator
install/config (including MIG). Four routers, one operational area.

**Mounted at:** `/api/inference`, `/api/huggingface`, `/api/model-uploads`, `/api/gpu-operator`

## Code map

- Backend: `backend/app/api/inference.py`, `backend/app/api/huggingface.py`, `backend/app/api/model_uploads.py`, `backend/app/api/gpu_operator.py`, `backend/app/services/inference_service.py`, `backend/app/services/inference_monitoring_service.py`, `backend/app/services/huggingface_service.py`, `backend/app/services/model_upload_service.py`, `backend/app/services/model_gallery_service.py`, `backend/app/services/gallery_verify.py`, `backend/app/services/deployment_profiles.py`, `backend/app/services/gpu_device_service.py`, `backend/app/services/gpu_operator_service.py`
- Frontend: `frontend/src/pages/Inference/`
- MCP tool: `mcp/src/waip_mcp/tools/inference.py`, `mcp/src/waip_mcp/tools/huggingface.py`, `mcp/src/waip_mcp/tools/gpu_operator.py` (no MCP tool for `model_uploads.py` yet)

## Key endpoints — `/api/inference`

| Method & path | Purpose |
|---|---|
| `GET /api/inference` | List all inference deployments |
| `GET /api/inference/monitoring` | Live snapshot of **label-opted-in** serving Deployments that also have a Service (health, replicas, max context, per-pod scrape status, prompt/generation TPS, rolling-window TTFT/e2e/queue-wait p95, success rate, KV occupancy and tokens, VRAM used/total MiB, performance issues, 7d `history` sparklines). Static path, registered before `/{name}` |
| `GET /api/inference/monitoring/summary` | Engine-level 24h (cap 168h) finished / aborted / worst TTFT p95 from persisted samples. Not an SLO. |
| `GET /api/inference/monitoring/attention` | Merged open issues + failed-undismissed imports + failed deploys. Not shown on the Monitoring page. |
| `GET /api/inference/monitoring/rules` | Alert-rule catalog, per-model subscriptions, notify email, and whether SMTP is configured. Viewer-readable. |
| `PUT /api/inference/monitoring/rules` | Save thresholds, which models are watched, and the mail address. Admin-only. Invalidates the 2s snapshot cache. Mail is sent when an incident opens if `SMTP_HOST` is set. |
| `GET /api/inference/monitoring/issues` | Open and unacknowledged historical serving issues. Unacknowledged rows survive the 7-day retention. |
| `POST /api/inference/monitoring/issues/{id}/acknowledge` | Human-ack an issue so it can age out. Admin-only. |
| `POST /api/inference/deploy` | Deploy a new vLLM/llama.cpp/whisper model (generates namespace/secret/PVC/deployment/service/HTTPRoute manifests) |
| `GET /api/inference/model-sources/nodes` | Node choices for a local host-path model source |
| `GET /api/inference/model-gallery` | List model weights staged under the gallery base path on a GPU node (verification, metadata, disk, `fit`, `deployments`; `include_gpu` query) |
| `GET /api/inference/model-gallery/node-capacity` | GPU allocatable / allocated / free per node (gallery deploy planning) |
| `GET /api/inference/model-gallery/vllm-image` | Check whether the required vLLM image exists on a node |
| `GET /api/inference/deployment-profiles` | Backend-owned CPU/memory/vLLM profiles in two groups (size tiers + 32K/128K/200K context tiers) with per-profile fit, a size-based recommendation, and `--max-model-len` clamped to the model's window when the caller passes `model_context` / `weight_bytes` / `model_type` |
| `GET /api/inference/gpu-devices` | Physical GPU inventory on a node (`nvidia-smi` + CDI device names) with committed utilization |
| `GET /api/inference/{name}` | Get one deployment record |
| `GET /api/inference/{name}/status` | Live Kubernetes status for a deployment |
| `PUT /api/inference/{name}` | Update (scale, resources, etc.) |
| `DELETE /api/inference/{name}` / `DELETE /api/inference/id/{id}` | Delete a deployment and its Kubernetes resources (by name or DB id, the latter for legacy invalid names) |
| `POST /api/inference/{name}/restart` \| `/stop` | Rolling restart / scale-to-zero |
| `GET /api/inference/{name}/logs` | Pod logs |
| `POST /api/inference/{name}/httproute` | Create an HTTPRoute for external API access |
| `POST /api/inference/{name}/add-to-gateway` | Register the model in the LiteLLM gateway |

## Key endpoints — `/api/huggingface`

| Method & path | Purpose |
|---|---|
| `POST /api/huggingface/ensure-pvc` | Ensure the `inference` namespace exists (legacy name — no longer creates a PVC itself) |
| `POST /api/huggingface/download` | Start a Kubernetes Job that downloads a HF repo into a new PVC |
| `GET /api/huggingface/jobs` \| `/jobs/{name}/logs` | List/inspect download jobs |
| `DELETE /api/huggingface/jobs/{name}` \| `POST .../stop` | Delete or stop a download job |
| `DELETE /api/huggingface/pvcs/{name}` | Delete a downloaded-model PVC |
| `GET /api/huggingface/models` | List local model PVCs; `refresh=true` runs per-PVC file-index Jobs (bounded by `WEAVERAI_HF_INDEX_MAX_SECONDS`), else returns the last cached listing |

## Key endpoints — `/api/model-uploads`

| Method & path | Purpose |
|---|---|
| `GET /api/model-uploads/capabilities` | Whether direct-to-S3 upload is available (Garage reachable, public endpoint resolvable) |
| `POST /api/model-uploads/presign` | Presign a single-part or multipart S3 PUT for a model file |
| `POST /api/model-uploads/complete-multipart` \| `/abort-multipart` | Finish or cancel a multipart upload |
| `POST /api/model-uploads/import` | Start a Kubernetes Job that streams the uploaded S3 object into a PVC or a node's hostPath |
| `POST /api/model-uploads/import-archive` | Upload a gallery archive through the backend (no S3) — creates a node import Job and returns **202**; extract continues asynchronously via operations polling |
| `GET /api/model-uploads/jobs` \| `/jobs/{job_name}/logs` | List/inspect import jobs |
| `POST /api/model-uploads/jobs/{job_name}/stop` \| `DELETE .../jobs/{job_name}` | Stop or delete an import job |
| `DELETE /api/model-uploads/pvcs/{pvc_name}` | Delete an uploaded-model PVC |

## Key endpoints — `/api/gpu-operator`

| Method & path | Purpose |
|---|---|
| `GET /api/gpu-operator/status` | GPU Operator install status from the cluster (live, not DB) |
| `GET /api/gpu-operator/resources` | Allocatable GPU resources per node |
| `GET /api/gpu-operator/mig/capabilities` | Detected MIG profile capabilities per node |
| `POST /api/gpu-operator/install` \| `/uninstall` | Helm install/uninstall of the operator |
| `GET/PUT /api/gpu-operator/config` | Persisted MIG configuration (manager enabled, strategy `single`/`mixed`, per-node overrides) — save without applying |
| `POST /api/gpu-operator/apply` | Apply the saved MIG config via `helm upgrade --install` |
| `GET/PUT /api/gpu-operator/values` | Raw `values.yaml` for the operator chart |
| `GET /api/gpu-operator/installation-logs` | Combined install/uninstall logs |

## Notes

- **Model deploy lifecycle:** `inference_service.deploy_model()` generates the
  full manifest set (namespace, auth secret, PVC if needed, Deployment or
  llama.cpp variant, Service, optional HTTPRoute) and applies them directly via
  the Kubernetes client — this does **not** go through the `pipeline.yaml`
  catalog engine described in
  [catalog-and-installations.md](catalog-and-installations.md); inference
  deployments are modeled as `InferenceDeployment` DB rows, not
  `InfrastructureComponent` catalog installs.
- **HF PVC/job flow:** a download is a Kubernetes Job (not a long-running
  pod) that pulls a HF repo into a PVC named deterministically from the repo id
  (`huggingface_service.pvc_name_for_hf_repo`); `storage_class_name` defaults to
  `WEAVERAI_SHARED_MODELS_STORAGE_CLASS` or the cluster default. `GET /models`
  without `refresh` is intentionally cheap (cached listing only) since indexing
  every PVC's files on each page load would be slow.
- **GPU Operator / MIG:** install is a Helm chart apply like any infrastructure
  component, but config is two-phase — `PUT /config` only persists intent to
  the `GPUOperatorConfig` DB row (validated: `mig_strategy` must be
  `single`/`mixed`, per-node overrides require non-empty `node_selector`/`mig_profile`
  and positive `mig_devices` counts), and a separate `POST /apply` actually
  runs the `helm upgrade --install` with the resulting MIG-parted ConfigMap and
  per-node labels. This split lets an admin stage a MIG config change without
  immediately disrupting running GPU workloads.
- `huggingface.py` has **no** `require_viewer`/`require_admin` dependencies at
  all — like the generic `components.py` router, it relies solely on the
  global middleware (which allows viewer GETs under `/api/huggingface` and
  blocks all non-GET for viewers).
- **`whisper` runtime (speaches):** third `inference_runtime`, serving
  speech-to-text via `ghcr.io/speaches-ai/speaches` (`:latest-cuda`/`:latest-cpu`,
  picked automatically from `gpu_count`). Unlike vLLM/llama.cpp it's purely
  env-var configured (`WHISPER__INFERENCE_DEVICE`, `PRELOAD_MODELS`,
  `UVICORN_PORT`, `API_KEY`) — `model_name` is always a Hugging Face repo id
  (required for both sources). With `model_source == "remote"` (default) it's
  downloaded automatically into a dedicated per-deployment PVC
  (`{name}-model-cache`, sized via `storage_size`). With
  `model_source == "local"` (no Hugging Face access) that PVC is skipped entirely — instead
  `local_model_path` (a directory on `target_node`, already in HuggingFace hub
  cache layout, e.g. produced by `huggingface-cli download <repo-id>`) is
  hostPath-mounted read-only at the same in-container path
  (`/home/ubuntu/.cache/huggingface/hub`), and `HF_HUB_OFFLINE=1` is injected
  so speaches never falls back to a network download on a cache miss. The
  preflight (`_validate_local_model_host_path`) additionally checks that a
  `models--<org>--<repo>` subdirectory matching `model_name` exists under
  `local_model_path` before the deployment is created, so a typo'd repo id
  fails fast with a clear error instead of a silent download attempt or a
  CrashLoopBackOff. `add_to_gateway` registers it in LiteLLM with
  `model_info.mode: "audio_transcription"` (not independently verified against
  a live self-hosted LiteLLM instance).

- **Serving Monitoring discovery:** `GET /api/inference/monitoring` is a
  viewer-readable live snapshot, not a DB listing. A card is **opt-in by
  label**, not guessed from the image or command, and not created by an
  `InferenceDeployment` row. The service lists Deployments/Services/Pods in
  `inference` plus any namespace referenced by those DB rows.

  Either label on the Deployment metadata **or** the pod template is enough:

  - `weaverai.io/type=inference` — stamped on UI-created Deployments by
    `inference_service` (`deploy` from Serving → Models)
  - `app.kubernetes.io/component=inference` — used by YAML-applied models
    (e.g. the `Installation/inference/` Whisper manifests)

  A matching Service is still required (selector ⊆ pod-template labels) so
  the scraper has a port. LiteLLM is excluded even if labeled. Unlabeled
  vLLM/llama.cpp Deployments do not appear — uploading weights or applying a
  generic vLLM Deployment is not enough. Runtime classification is only used
  to choose card contents (generate vs embed vs Whisper) after the label
  match. DB rows only widen the namespace set and optionally supply a proven
  max-context fallback.

  Example for a YAML-applied Deployment:

  ```yaml
  metadata:
    labels:
      app.kubernetes.io/component: inference
  spec:
    selector:
      matchLabels:
        app.kubernetes.io/name: my-model
    template:
      metadata:
        labels:
          app.kubernetes.io/name: my-model
          app.kubernetes.io/component: inference
  ---
  apiVersion: v1
  kind: Service
  spec:
    selector:
      app.kubernetes.io/name: my-model
    ports:
      - port: 8000
        targetPort: 8000
  ```

  Metrics are read through the connected cluster's Kubernetes **pod-proxy**
  (`/api/v1/namespaces/{ns}/pods/{pod}:{port}/proxy/metrics`) — not ClusterIP
  DNS — so remote clusters work. Port comes from the Service/Deployment spec
  (numeric or named). The scrape is **label-aware**: histogram `le` buckets,
  `vllm:cache_config_info` labels, and `finished_reason` on
  `vllm:request_success_total` are preserved (the older name-only flatten is
  still used for token counters and gauges). TPS is
  `(current_counter - previous_counter) / elapsed_seconds` from the newest
  adjacent scrape pair (`vllm:prompt_tokens_total` /
  `vllm:generation_tokens_total`, plus version aliases). Latency is
  **TTFT p95, e2e p95, and queue-wait p95** over a ~60s rolling window of
  histogram bucket deltas, merged additively across ready pods, gated on a
  minimum observation count (20). That p95 is a short live window, not a 24h
  SLO chart. Success rate is windowed `stop+length` over `stop+length+abort`
  from `request_success_total`; it measures what the engine finished, not
  gateway HTTP errors. KV occupancy is `gpu_cache_usage_perc` normalized from
  a 0–1 fraction to percent. Avg/max are across replica pods in this scrape,
  not over time — a one-replica model shows a single %. Used/total KV tokens are
  `usage_fraction * num_gpu_blocks * block_size` when `cache_config_info` is
  present, otherwise percent only. **VRAM** on the card is framebuffer
  used/total in MiB (`28 MiB / 140,000 MiB`), not the Kubernetes resource
  request (`1 × nvidia.com/gpu`). Values come from `DCGM_FI_DEV_FB_USED` /
  `DCGM_FI_DEV_FB_FREE` on the serving pod's `/metrics` when present, else
  from a same-node `nvidia-dcgm-exporter` pod (GPU Operator) scraped the same
  pod-proxy way, else byte gauges such as `vllm:gpu_memory_usage_bytes`. If
  none of those exist, the card falls back to the allocation count. Health is Kubernetes readiness
  (`stopped` / `healthy` / `degraded` / `starting` / `unhealthy`); a metrics
  timeout does not change health. Max context is parsed from live container
  args (`--max-model-len`, llama.cpp `-c` / `--ctx-size`) and only falls back
  to the DB `context_window` when that value was actually injected. Whisper
  reports request/health if exposed; token TPS, token context, and histogram
  latency are not applicable. Process-local TTL + single-flight cache avoids
  multiplying Kubernetes calls; a failed scrape keeps the previous successful
  snapshot. **Performance issues** (queue backlog, low engine success, high
  queue-wait p95, KV pressure, CrashLoop, OOMKilled) are written to
  `inference_performance_issues` in the platform SQLite DB and shown on the
  card as stacked “Warning — …” (queue/latency/success/KV/scrape) and
  “Error — …” (OOM/crash) lines — every open kind, plus the latest closed
  issue of any other kind from the last 7 days. That is an incident log, not
  a 24h SLO. Scalar scrapes are kept 7 days in `inference_metric_samples` for
  card look-back (Now / 6h / 1d / 2d / 5d / 7d / Custom). Alert rules
  (`GET`/`PUT /api/inference/monitoring/rules`) live in a singleton
  `inference_monitoring_settings.rules_json` row: queue backlog, queue-wait
  p95, low success, and KV pressure ship **on** at today's constants; TTFT
  p95 > 1s (`high_ttft`) and low tok/s (`low_tps`) ship **off**. Admins pick
  which models those checks apply to and an email for mail when an incident
  opens (`SMTP_HOST` and related settings; without a host the address is
  stored but nothing is sent). OOM/crash/
  unhealthy stay always-on and are not in the picker. A breach must hold
  across the sustain window (10s, 30s for low TPS) before an incident opens,
  and must fall a 10% margin past the threshold before it closes, so a model
  sitting on the line does not flood Performance. Histogram **bucket** samples are still not persisted — see
  [inference-metrics-history.md](../../architecture/inference-metrics-history.md)
  for the SLO follow-up. Not exposed over MCP in v1. No feature flag. The
  user-facing page (card labels, look-back, Alert rules dialog) is documented in
  [frontend monitoring.md](../../frontend/pages/monitoring.md).

- **Direct-to-S3 model upload:** browser gets a presigned S3 PUT (or
  multipart) URL and uploads the (multi-GB) file straight to the in-cluster
  Garage S3 store — the bytes never pass through this backend process. Once
  the object lands in S3, an import Job (Kubernetes-native, no DB row) streams
  it into either a shared PVC (mirroring `huggingface_service`'s per-repo PVC
  pattern) or a specific node's hostPath, then optionally deletes the source
  object. `model_upload_service.py` deliberately reuses `backup_service`'s
  Garage/S3 plumbing (`ensure_default_garage_target`, `resolve_public_endpoint`)
  rather than a parallel credential system — that helper is a plain function,
  not gated behind `BACKUP_FLAG`, so model uploads work even when Backups is
  disabled. The frontend `UploadModel` page deep-links into the existing
  `DeployModelModal` once an import Job succeeds.

## Services

- `inference_service.py` — manifest generation + full deployment lifecycle.
- `inference_monitoring_service.py` — label-opt-in discovery (`weaverai.io/type=inference` or `app.kubernetes.io/component=inference` plus a matching Service) + pod-proxy `/metrics` scrape + TPS / rolling-window latency p95 / KV occupancy / VRAM / performance issues / 7d scalar history / alert-rule catalog for Serving → Monitoring.
- `huggingface_service.py` — HF download jobs, PVC naming/discovery, model file indexing.
- `model_upload_service.py` — presigned S3 upload/multipart, import Job lifecycle, PVC/hostPath destinations; reuses `backup_service`'s Garage credential/endpoint helpers.
- `gpu_operator_service.py` — Helm install/uninstall, MIG config persistence + apply, capability/resource detection.
- `kubectl_runner.py` — shared `run_kubectl()` used by inference/HF/model-upload services (kept dependency-free specifically to avoid a circular import between them; see [overview.md](../overview.md)).

## Auth / RBAC

There is no per-route `require_viewer` / `require_admin` on these routers.
Identity and role live solely in `main.py`'s `authz_middleware`: `/api/inference`,
`/api/gpu-operator`, `/api/huggingface`, and `/api/model-uploads` are all on
`viewer_allowed_prefixes`, so viewers may `GET`/`HEAD` (including
`GET /api/inference/monitoring` and `GET /api/inference/monitoring/rules`) and every non-GET is admin-only. Writes such
as `/presign` and `/import` stay admin-only because viewers are blocked on
non-GET/HEAD.
