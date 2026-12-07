# Inference metrics history

Serving Monitoring shows a **live snapshot** for the big numbers on each card.
It also writes those fleet-merged scalars into the platform's SQLite database
so each card can draw a 7-day sparkline and offer a look-back (Now, 6h, 1d, 2d,
5d, 7d, Custom). This page describes what is stored, what it can and cannot be
used for, and the design for a future histogram-based SLO view.

For the page itself see [frontend/pages/monitoring.md](../frontend/pages/monitoring.md);
for the scrape algorithm see [backend/routers/inference.md](../backend/routers/inference.md).

## What is stored today

Two tables in the platform DB:

- **`inference_metric_samples`** — one row per model per scrape (~5s, matching
  the UI poll), kept for **7 days**:
  - identity: `sampled_at`, `namespace`, `name`
  - throughput: `prompt_tps`, `generation_tps`
  - capacity: `gpu_cache_usage_pct`, `gpu_memory_used_mib`
  - live-window snapshots: `ttft_p95_ms`, `success_rate`, `requests_waiting`
  - engine counters: `requests_finished_total`, `requests_aborted_total`
    (cumulative; headline totals use per-model deltas)
- **`inference_performance_issues`** — a compact incident log (queue backlog,
  low success, high queue-wait p95, KV pressure, CrashLoop, OOMKilled, ...).
  Unacknowledged incidents survive the 7-day retention until an admin
  acknowledges them (`POST /api/inference/monitoring/issues/{id}/acknowledge`).

The monitoring snapshot embeds a downsampled `history` array (at most 504
points over 7 days) on each model. Rolling-median baselines computed from
`inference_metric_samples` are returned next to the live value so a card can
show a vs-baseline delta. No Prometheus or Grafana deployment is needed.

Admins choose alert rules (queue, success, KV, optional TTFT p95 and low tok/s)
**per model** in the Alert rules dialog, plus an email address notified when an
issue opens (requires `SMTP_HOST` and related settings).

## Why this is not an SLO

Do not derive contractual latency, throughput or availability numbers from the
live card or from the sparkline TTFT values.

| Property | Live card (~60s window) | An SLA window (typically 24h or 30d) |
|---|---|---|
| Sample | Completions in the last minute | Every completion in the compliance period |
| p95 | Quantile of a short histogram delta | Quantile of the merged histogram over the period |
| Restart | Window resets to "collecting" | Must survive backend restarts and pod rolls |
| Quiet traffic | p95 gated off below 20 completions | A 24h p95 is still defined |

A time series of 60-second p95 values is **not** a 24h p95: averaging those
points, or taking their p95, gives a p95-of-p95s. A real SLO needs persisted
**histogram bucket deltas** (or raw counters) merged over the compliance window,
the same way the live card already merges pods. Histogram buckets are **not**
persisted today.

Scalars are fine for the other axes: generation tok/s, success/abort counts, KV
occupancy percent, ready replicas.

## Design: histogram-merge SLOs (not implemented)

The following is a design sketch for a future history API; none of it exists yet.

### What to store

One row per model (not per pod) per sample interval, from the same pod-proxy
scrape that already runs:

- identity: `sampled_at`, `namespace`, `name`, `runtime`
- throughput: `prompt_tps`, `generation_tps` (nullable)
- availability: `success_delta`, `abort_delta` (windowed finish-reason counts)
- latency: compact TTFT / e2e / queue-wait **bucket-delta maps** (le → count);
  skipped when the scrape had no histogram
- capacity: `gpu_cache_usage_pct_avg/max`, `kv_cache_tokens_used/total`
- health: `replicas_ready`, `replicas_desired`, `health`

No pod-level rows (the fleet merge already happened) and no flattened
`/metrics` text.

### Cadence and retention

| Tier | Resolution | How | Keep |
|---|---|---|---|
| Raw | 15s | Persist at most every 15s even if the UI polls faster | 24h |
| Hourly rollup | 1 min | Merge histogram deltas; average TPS; sum success/abort | 7d |
| Daily rollup | 5 min | Same merge | 30d |

A 24h p95 is the quantile over the raw 15s bucket deltas (or the 1-min rollups
once raw has expired). A 30d p95 uses the 5-min tier. A model's rows are
dropped when its Deployment disappears, after a short grace period.

### Storage choice

SQLite in the existing platform DB rather than a new Prometheus:

- Metrics already come through the Kubernetes pod-proxy; there is no
  assumption that in-cluster Prometheus exists, especially on remote clusters
  whose token can only pod-proxy.
- The backend already owns SQLite, backups and RBAC for `/api/inference`.
- Histogram maps are small JSON (vLLM's default bucket set has tens of bounds).

Alternatives considered: in-cluster Prometheus + Grafana (an extra catalog
component and RBAC, no help for pod-proxy-only remote clusters), flat files
(no query path), and Langfuse / LiteLLM spend data (a different signal: traces
and billed tokens, not engine latency).

### Aggregation rules

- Throughput over a range: mean and min of `generation_tps` (embedding models:
  `prompt_tps`), with sample coverage reported.
- Availability: `sum(success_delta) / sum(success_delta + abort_delta)` —
  engine-finish only; gateway 5xx is out of scope unless LiteLLM or the
  HTTPRoute is scraped into a separate series.
- Latency: **sum bucket maps, then `histogram_quantile(0.95)`**; never average
  stored p95s. Same 20-observation gate, applied to the range.
- KV: time-weighted average occupancy plus max.

API sketch: `GET /api/inference/monitoring/history?name=&from=&to=&step=`,
returning the live snapshot's field names plus `bucket_count`; viewer-readable
like the live route.

### Open questions

1. 15s raw vs scrape-aligned 5s for the 24h tier (5s only helps debug
   sub-minute bursts).
2. SQLite vs a sidecar Prometheus, if kube-prometheus-stack ever becomes a
   default component.
3. Whether gateway HTTP availability belongs in the SLO.

Until histogram buckets are persisted, treat the live card plus 7-day scalars
as operational history, not a compliance window.
