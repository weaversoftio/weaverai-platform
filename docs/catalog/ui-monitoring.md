# UI & Monitor (`Installation/apps/ui-monitoring/`)

Manage UI dashboards and monitoring components (`category.yaml` title "UI &
Monitor").

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `headlamp` | Kubernetes web UI for managing and monitoring the cluster. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/ui-monitoring/headlamp/pipeline.yaml) |
| `kube-prometheus-stack` | Combined Prometheus Operator + Prometheus + node-exporter (per-node CPU/memory/disk/network) + kube-state-metrics + Grafana. Backs the Assistant's `cluster_monitoring` MCP tool domain, which queries Prometheus's HTTP API directly. Grafana is bundled only as an optional dashboard UI. | yes (Grafana, optional) | `RELEASE_NAME` (default `kube-prometheus-stack`), `NAMESPACE` (default `monitoring`), `HTTPROUTE_HOSTNAME` | [pipeline.yaml](../../Installation/apps/ui-monitoring/kube-prometheus-stack/pipeline.yaml) |
| `langfuse` | Open-source LLM engineering platform — trace, evaluate, and optimize LLM applications. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/ui-monitoring/langfuse/pipeline.yaml) |
| `metrics-server` | Aggregates CPU/memory usage from the kubelet Summary API and exposes it via `metrics.k8s.io` (powers `kubectl top` and HPA). Pure infrastructure — no UI; the Assistant's monitoring tools read from `kube-prometheus-stack`'s Prometheus instead, since `metrics.k8s.io` has no history and no disk/network signal. | no | `RELEASE_NAME`, `NAMESPACE` (default `kube-system`), `KUBELET_INSECURE_TLS` | [pipeline.yaml](../../Installation/apps/ui-monitoring/metrics-server/pipeline.yaml) |
| `zot` | UI proxy that exposes a host-level Zot container registry through the platform Gateway (fronts the registry bootstrapped by `Installation/core/registry/install-zot.sh`). | yes | `ZOT_EXTERNAL_URL`, `HTTPROUTE_HOSTNAME` | [pipeline.yaml](../../Installation/apps/ui-monitoring/zot/pipeline.yaml) |

## Notes

- `zot`'s pipeline description states it exposes "a host Zot registry" — this
  is the same Zot registry bootstrapped by `Installation/core/registry/`
  (see [core-bundles.md](core-bundles.md)); `zot` here is only the
  in-cluster UI proxy in front of it, not a second registry.
- `headlamp` and `langfuse` are standalone; no verified cross-component
  dependency was found in their `pipeline.yaml`/`values.yaml`.
- `metrics-server`'s `KUBELET_INSECURE_TLS` var defaults to `"true"` because
  this platform's own installer (`Installation/install-k8s.sh`) bootstraps a
  single-node kubeadm cluster whose kubelet serving certificates are
  self-signed and not CA-trusted by default — without the flag every scrape
  fails with `x509: certificate signed by unknown authority`. Set it to
  `"false"` at install time for clusters with properly CA-signed kubelet
  serving certs.
- `kube-prometheus-stack`'s `values.yaml` pins conservative resource
  requests/limits on every subcomponent, disables Alertmanager (not used by
  any tool domain today), and shortens Prometheus's retention to `6h` —
  upstream defaults (10d retention, unbounded resources) are sized for
  multi-node production clusters, not the small single-node clusters this
  platform's installer typically produces. Its optional `httproute.yaml`
  targets the Grafana subchart's Service, `{RELEASE_NAME}-grafana` on port
  `80` (verified against the vendored chart's rendered templates).
- Installing `kube-prometheus-stack` + `metrics-server` + `security/trivy-operator`
  (see [security.md](security.md)) goes through the existing generic
  install/approval flow — no bespoke install code was added for any of them.

## See also

- [overview.md](overview.md) for the pipeline/category schema and install flow.
