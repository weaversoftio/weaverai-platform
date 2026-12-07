# Serving Monitoring

Live health and performance cards for models serving in the cluster, with a 7-day look-back, an incident log that survives until a human acknowledges it, and admin-tunable alert rules with optional email. No Prometheus or Grafana required: metrics are read through the Kubernetes pod-proxy of the connected cluster.

## Where to find it in the UI

| What | Sidebar / URL |
|---|---|
| **Monitoring dashboard** | Serving → **Monitoring** — `/inference/monitoring` (always listed; no feature flag) |
| **Gallery imports** (progress / failures) | Serving → **Models** — `/inference/models#gallery-imports` |
| **Alert rules** (admin only) | Monitoring page header → **Alert rules** button (dialog) |
| **Deployment logs** (for a card's model) | Serving → **Models** → **View Logs** — `/inference/models/:name/logs` |
| **Deploy a new model** | Serving → **Models** → Deploy, or Serving → **Model Gallery** → Deploy |

Viewers can open the dashboard and read rules; only admins see **Alert rules**.

## What gets a card

A card is **opt-in by label**, not guessed from the image or command, and not created by an `InferenceDeployment` DB row. The backend lists Deployments/Services/Pods in `inference` plus any namespace referenced by DB rows, and shows a card when **both** hold:

1. The Deployment metadata **or** its pod template carries one of:
   - `weaverai.io/type=inference` — stamped automatically on deployments created from Serving → Models or Model Gallery
   - `app.kubernetes.io/component=inference` — for YAML-applied models (e.g. `Installation/inference/`)
2. A Service selects those pods (selector ⊆ pod-template labels), so the scraper has a port.

LiteLLM is excluded even if labeled. Uploading weights to the Model Gallery or applying an unlabeled vLLM Deployment does **not** create a card; the empty state names the two labels. Runtime (vLLM generate / vLLM embed / llama.cpp / Whisper) is only used to pick card contents after the label match. See the YAML example in [backend inference.md](../../backend/routers/inference.md#notes).

## Page anatomy

```mermaid
flowchart TD
  P[Monitoring page] --> Hline[Headline totals for the selected look-back]
  P --> L[Look-back chips: Now 6h 1d 2d 5d 7d Custom]
  P --> F[Model filter: search, All/None/Problems/Healthy, checkboxes]
  P --> G[Card grid]
  G --> C[Model card]
  C --> H[Header: name, runtime, namespace, Ready badge, replicas, restarts]
  C --> S[Stats with sparklines + status badge + guide]
  C --> T[Activity log: samples with traffic]
  P --> R[Alert rules dialog - admin]
```

### Top of page

- **Alert rules** (admin) — opens the rules dialog (see below).
- **Look-back chips** — shared by every card: **Now**, **6h**, **1d**, **2d**, **5d**, **7d**, **Custom**. **Now** still requests 6h of sparkline history (`NOW_GRAPH_HOURS`) and labels the headline **6h**. Custom sends `ceil(spanHours)` clamped 1–168; never `hours=0`.
- **Live freshness** — `Live · updated Xs ago` from `snapshot.sampled_at`. After 3 consecutive poll failures, live polling stops and **Resume live updates** restarts it (no full page refresh).
- **Headline totals** — shown when samples exist for the selected window. Engine-level finished requests, aborted count, and slowest TTFT p95 (`GET /api/inference/monitoring/summary?hours=`, cap 168). Built from persisted `requests_finished_total` / `requests_aborted_total` deltas plus max `ttft_p95_ms`. Hidden when empty. Labelled as engine-reported, not an SLO.
- **Issues** — on each card **Problems** row (`performance_issues`). **Now** lists **ongoing** issues (plus scrape warnings). Admins can **Acknowledge** an ongoing issue that has an `id`; that stamps `acknowledged_at/by/note` and hides the button, but does **not** close or hide the issue. Viewers do not see Acknowledge. There is no page-level Needs attention / Alerts panel. Failed imports stay on Models (**Gallery imports**).
- **Model filter** — search box, **All / None / Problems / Healthy** presets, then one checkbox per discovered model. Hidden models are stored in `localStorage` under `weaverai.monitoring.hidden-models` (per browser, pruned when a model disappears). Empty copy: **No serving models discovered** vs **No models match “…”** vs **No models selected**.
- **Banners** — cluster token cannot pod-proxy (403), first-load error, acknowledge failure, and *Live updates paused after repeated failures* with **Resume live updates**.

### Model card

Header: model name, runtime label (`vLLM`, `vLLM embed`, `Whisper`, `llama.cpp`), namespace, a **Ready** badge (Kubernetes pod readiness — `Stopped` / `Healthy` / `Degraded` / `Starting` / `Unhealthy`, not overall SLA health), `ready/desired` replicas, restart count, and a health detail line (e.g. CrashLoopBackOff reason).

Stats (each with an info tooltip, a status badge **Good / Watch / Needs attention / Idle**, a one-line guide with a suggested action, and a sparkline that keeps peak values so spikes do not vanish when traffic stops):

| Card label | Backend field(s) | Notes |
|---|---|---|
| **Problems** (wide) | `performance_issues` | On **Now**: ongoing issues plus scrape warnings. Admins get **Acknowledge** when the issue has an `id` and is not yet acknowledged; ack keeps the row and shows “Acknowledged by …”. On look-back: issues overlapping the window. `Warning —` for queue/latency/success/KV/scrape, `Error —` for OOM/crash/unhealthy. |
| **Response time** (wide) | `ttft_p95_ms` (+ `e2e_p95_ms`, `queue_wait_p95_ms`, `latency_sample_count`) | TTFT p95 over a ~60s rolling window, gated on ≥20 completions. Look-back shows the slowest moment. |
| **Success** | `success_rate` | Engine-finished `stop+length` over `stop+length+abort`; gateway HTTP 5xx are out of scope. Look-back shows the lowest point. |
| **Waiting in line** | `requests_running`, `requests_waiting` | Queue depth from the engine. Look-back shows the longest line. |
| **Token/Sec** (Whisper: **Throughput**) | `generation_tps` (embed models: `prompt_tps`) | Counter delta between the newest two scrapes. `Idle` when nothing is running. |
| **Reading speed** (vLLM generate only) | `prompt_tps` | Prompt tokens/s. |
| **Memory for conversations** | `gpu_cache_usage_pct_avg/max`, `kv_cache_tokens_used/total` | KV-cache occupancy (vLLM). Not physical GPU compute utilization and not model weight size. |
| **GPU** | `gpu.index`, `gpu.name`, `gpu.uuid` | Physical card identity when matched. **Time-sliced** badge when `gpu.sharing_mode=time-slicing`. |
| **Physical GPU utilization** | `gpu.utilization_pct` | Always labelled “Physical GPU utilization” (DCGM `DCGM_FI_DEV_GPU_UTIL` for the matched card). Time-sliced tooltip: the card may be shared with other workloads. |
| **GPU VRAM** | `gpu.memory_*` / flat `gpu_memory_used_mib/total_mib` | Framebuffer **used / total MiB** on the **matched physical GPU** (not a node sum). From DCGM UUID/index match (gallery pin, pod attribution, or single-GPU node). **GPU metrics unavailable** when the workload is GPU-backed but unmatched on a multi-GPU node. |

Below the stats: an **Activity log** (`<details>`) listing samples with traffic in the window, and the external hostname if an HTTPRoute exists.

Status colouring on **Now** comes from the backend `metric_status` band (which applies the admin's saved thresholds). On look-back the card judges the worst moment in the window against the shipped defaults in `DEFAULT_THRESHOLDS` (`Monitoring.tsx`), so guide text says "default".

### Look-back

Chips on the **page header** (one range for all cards): **Now**, **6h**, **1d**, **2d**, **5d**, **7d**, **Custom** (two `datetime-local` inputs). Now shows the live scrape with a 6h sparkline; other ranges overlay the SQLite sample series (`history`, ≤504 downsampled points over 7 days) and the issues in that window. "No samples in this range yet" appears when the series is empty. This is operational history, not an SLO report — see [inference-metrics-history.md](../../architecture/inference-metrics-history.md).

`?preview=N` (2–8) on the URL duplicates the first card N times with sample names for layout testing; it does not hit the backend differently.

## Alert rules (admin)

Dialog opened from the page header; rules are fetched only when it opens (`GET /api/inference/monitoring/rules`) and saved with `PUT`. Three sections:

1. **Send mail to** — one or more addresses (comma/semicolon separated). Mail is sent when an issue **starts** on a model that has that rule picked. If `SMTP_HOST` is unset the address is saved and the dialog says so; issues still show on the card.
2. **Thresholds** — shared across models. One number input per rule, clamped to `min_threshold`/`max_threshold`.
3. **Models** — one fieldset per serving model with a checkbox per rule. A model with no saved picks uses the rules whose `enabled` default is on. Pod crash / OOM / unhealthy are always-on and not in the picker.

Rule catalog (`MONITORING_RULE_SPECS` in `inference_monitoring_service.py`; `key` doubles as the issue `kind`):

| Key | Label | Bad when (default threshold) | Ships | Sustain |
|---|---|---|---|---|
| `queue_backlog` | Requests queueing up | above **8** requests | on | 10s |
| `high_latency` | Long queue wait (p95) | above **500** ms | on | live scrape only (metric not persisted) |
| `low_success` | Requests failing | below **95** % | on | 10s |
| `kv_pressure` | KV cache nearly full | above **95** % | on | 10s |
| `high_ttft` | Slow time to first token (p95) | above **1000** ms | off | 10s |
| `low_tps` | Low tokens per second | below **10** tok/s (while work is in flight) | off | 30s |

Always-on, not configurable: `oom`, `crash`, `unhealthy`.

Incident hysteresis: a breach must hold for the sustain window (checked against the persisted sample series so it works across uvicorn workers) before an incident opens, and must fall 10% past the threshold (`CLEAR_MARGIN = 0.9`) before it closes. A re-open within 2 minutes of an existing row's start reuses that row; the card's issue list shows every open row plus at most 50 closed rows.

## How the numbers are produced

Short version — the full algorithm is in [backend inference.md](../../backend/routers/inference.md#notes):

- The frontend polls `GET /api/inference/monitoring` every **5s** without overlapping requests; the backend serves a **2s TTL, single-flight** cached snapshot (`cache_hit` in the response). After 3 consecutive failures polling stops until **Resume live updates**.
- Each ready pod's `/metrics` is scraped through `/api/v1/namespaces/{ns}/pods/{pod}:{port}/proxy/metrics` (2s per pod, 8s overall deadline, 8 workers). The port comes from the Service/Deployment (numeric or named).
- TPS = counter delta / elapsed between the newest adjacent scrape pair. Latency p95 = histogram bucket deltas merged additively across pods over ~60s, ≥20 observations. KV % = `gpu_cache_usage_perc` × 100.
- A failed scrape keeps the last successful snapshot; a metrics timeout does not change health.
- Max context is parsed from live container args (`--max-model-len`, llama.cpp `-c`/`--ctx-size`), falling back to the DB `context_window` only when it was actually injected.

## Storage

All in the platform SQLite DB; no migration framework (guards in `database.py`).

| Table | Purpose | Retention |
|---|---|---|
| `inference_metric_samples` | One fleet-merged scalar row per model per scrape (≥5s apart): TPS, KV %, TTFT p95, success, queue, VRAM MiB, `requests_finished_total`, `requests_aborted_total`. Feeds `history`, the rolling-median `baseline`, sustain checks, and the 24h headline. | 7 days; rows for models gone >1h are dropped |
| `model_import_operations` | Gallery imports on Models (phase, status, error). | Last 50 finished rows |
| `inference_performance_issues` | Incident log (`kind`, `summary`, `started_at`, `ended_at`, `acknowledged_*`). | 7 days after close **unless unacknowledged** |
| `inference_monitoring_settings` | Singleton `rules_json`: `{rules: {key: {enabled, threshold}}, email, subscriptions}`. Legacy flat `{key: {...}}` blobs still load. | — |

Histogram **buckets** are not persisted, so there is no true 24h/30d p95 — see [inference-metrics-history.md](../../architecture/inference-metrics-history.md) for the design.

## Configuration

| Setting | Default | Env |
|---|---|---|
| SMTP host (unset = mail off) | `""` | `SMTP_HOST` |
| SMTP port | `587` | `SMTP_PORT` |
| SMTP user / password | `""` | `SMTP_USER`, `SMTP_PASSWORD` |
| From address | `smtp_user`, else `weaverai@localhost` | `SMTP_FROM` |
| STARTTLS | `true` | `SMTP_STARTTLS` |

Scrape cadence, retention, thresholds, and sustain windows are module constants in `inference_monitoring_service.py` (not env-configurable). No feature flag gates monitoring.

## API reference

All under `/api/inference`. `GET` is viewer-readable; non-GET is admin-only via `authz_middleware`.

| Method & path | Purpose |
|---|---|
| `GET /api/inference/monitoring` | Snapshot: `models[]` (`InferenceModelMetrics` incl. nested `gpu` / `InferenceModelGpuMetrics` for physical card identity + util/VRAM, plus `history`, `baseline`, `metric_status`, `performance_issues`, `pods`), `sampled_at`, `cache_hit`. 400 = no cluster; 403 = token cannot pod-proxy. |
| `GET /api/inference/monitoring/rules` | Rule catalog with saved `enabled`/`threshold`, `email`, `smtp_configured`, per-model `subscriptions`. |
| `PUT /api/inference/monitoring/rules` | Body `{rules: [{key, enabled, threshold}], email?, subscriptions?: [{namespace, name, rule_keys}]}`. Invalidates the snapshot cache. |
| `GET /api/inference/monitoring/summary?hours=24` | Engine-level totals (`total`, `aborted`, `worst_ttft_p95_ms`, `buckets[]`, `empty`). `hours` 1–168. |
| `GET /api/inference/monitoring/attention` | Merged issues + failed imports + failed deploys. Not rendered on the Monitoring page (card **Problems** + Models imports). |
| `GET /api/inference/monitoring/issues?include_acknowledged=false` | Open + unacknowledged issues, newest first, max 200. |
| `POST /api/inference/monitoring/issues/{id}/acknowledge` | Body `{note?}`. Records actor from the request user. 404 if unknown. |

Not exposed over MCP yet.

## Code map

| Layer | Path |
|---|---|
| Page (cards, look-back, filter, headline, Alert rules dialog) | `frontend/src/pages/Inference/Monitoring.tsx` (+ `Monitoring.test.tsx`) |
| Styles | `frontend/src/pages/Inference/Inference.css` (`inference-monitor-*`, `inference-lookback-*`, `inference-rules-*`, `inference-alert-*`) |
| API client | `frontend/src/services/api/inference.ts` (`getInferenceMonitoring`, `getInferenceMonitoringSummary`, `getInferenceMonitoringAttention`, `getInferenceMonitoringRules`, `updateInferenceMonitoringRules`, `acknowledgeInferenceMonitoringIssue`) |
| Types | `frontend/src/types/domain.ts` (`InferenceMonitoringSnapshot`, `InferenceMonitoringSummary`, `MonitoringAttentionItem`, `InferenceModelMetrics`, `InferenceMonitoringRule*`, `InferenceModelIssue`) |
| Routes | `backend/app/api/inference.py` (`/monitoring`, `/monitoring/summary`, `/monitoring/attention`, `/monitoring/rules`, `/monitoring/issues`, `/monitoring/issues/{id}/acknowledge`) |
| Discovery, scrape, math, issues, history, rules, mail | `backend/app/services/inference_monitoring_service.py` |
| Schemas | `backend/app/schemas.py` (`InferenceMonitoring*`, `InferenceModelMetrics`, `InferenceMetric*`) |
| Tables | `backend/app/models.py` (`InferenceMetricSample`, `InferencePerformanceIssue`, `InferenceMonitoringSettings`) |
| SMTP settings | `backend/app/config.py` (`smtp_*`) |
| Tests | `backend/tests/test_inference_monitoring.py`, `frontend/src/pages/Inference/Monitoring.test.tsx` |

## Prerequisites

- **Cluster connected** with a token that can `get`/`list` deployments, services, pods and `get` `pods/proxy` in the serving namespaces.
- **Labeled Deployment + Service** (see *What gets a card*).
- **Engine metrics** — vLLM `/metrics` for TPS/latency/KV; Whisper reports health/requests only.
- **DCGM** (optional) — same-node `nvidia-dcgm-exporter` scraped for per-UUID framebuffer + `DCGM_FI_DEV_GPU_UTIL`. Matched to a model via gallery pin UUID/index, DCGM pod labels, or a single-GPU node. Never summed across cards on the node.
- **SMTP** (optional) — for alert mail.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| "No serving models discovered" though a model is running | Deployment missing `weaverai.io/type=inference` / `app.kubernetes.io/component=inference`, or no Service selects its pods |
| Banner "cluster token cannot proxy pod metrics" | RBAC: grant `get`/`list` on deployments, services, pods and `get` on `pods/proxy` |
| "Live updates paused after repeated failures" | 3 consecutive poll failures; refresh the page |
| Response time shows `—` / "collecting" | Fewer than 20 completions in the last ~60s, or engine exposes no TTFT histogram |
| Token/Sec is `Idle` / 0 | No requests running; normal when the queue is empty |
| GPU VRAM "Not reported" / "GPU metrics unavailable" | No matched physical GPU (multi-GPU node without pin UUID/index) and no vLLM byte gauge; or CPU-only card with no VRAM metrics |
| Alert email never arrives | `SMTP_HOST` unset (dialog says so), rule not picked for that model, or breach did not hold for the sustain window |
| Issue keeps reappearing | Value oscillating around the threshold; incidents close only 10% past it |
| Card missing after a redeploy | Samples for a model absent >1h are dropped; history restarts |
| Sparkline p95 used as an SLA number | Do not — it is p95-of-live-windows, see [inference-metrics-history.md](../../architecture/inference-metrics-history.md) |

## Related docs

- [inference.md](inference.md) — all Serving routes
- [model-gallery.md](model-gallery.md) — staging and deploying the models that show up here
- [backend inference router](../../backend/routers/inference.md) — scrape algorithm and YAML label example
- [inference-metrics-history.md](../../architecture/inference-metrics-history.md) — what is stored vs the histogram-merge SLO design

