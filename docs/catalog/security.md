# Security (`Installation/apps/security/`)

Manage cluster security scanning and posture-auditing components
(`category.yaml` title "Security", order 7).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `trivy-operator` | Continuously scans cluster workloads for image CVEs (and other security-posture signals) and publishes results as Kubernetes custom resources (`VulnerabilityReport`, etc. — `vulnerabilityreports.aquasecurity.github.io`). No web UI; the Assistant's `security_audit` MCP tool domain reads the CRs directly. | no | `RELEASE_NAME` (default `trivy-operator`), `NAMESPACE` (default `trivy-system`) | [pipeline.yaml](../../Installation/apps/security/trivy-operator/pipeline.yaml) |

## Core protect-platform (not a catalog app)

Delete protection for main platform resources lives under
[`Installation/core/protect-platform/`](../../Installation/core/protect-platform/README.md)
(agent `weaverai-agent-no-delete` ClusterRole + `ValidatingAdmissionPolicy` deny-delete
for `weaverai.io/protected` objects, core Helm release secrets, and labeled PVCs).
It is applied by `core/weaverai/install.sh` by default (`PROTECT_PLATFORM=true`; set it to `false` to skip).

## Notes

- `trivy-operator` installs its own CRDs (bundled under the chart's `crds/`
  directory, applied automatically by Helm) — no separate CRD-install step
  in `pipeline.yaml`.
- Scans are **queued, not instant**. `trivy-operator` runs one scan Job per
  unique image it needs to cover, capped by `operator.scanJobsConcurrentLimit`
  in `values.yaml` (set to `2` here, down from the chart's upstream default of
  `10`, to avoid starving real workloads on the small single-node clusters
  this platform's installer typically produces). A freshly-deployed image can
  take minutes — not seconds — before a `VulnerabilityReport` CR exists for
  it. Any tooling built against this component (see the `security_audit` tool
  domain in [`docs/mcp/tool-domains.md`](../mcp/tool-domains.md)) must report
  "pending scan" as a distinct state from "clean" (a completed scan with no
  findings) — never conflate the two.
- Installing `trivy-operator` goes through the existing generic
  install/approval flow (same as any other cataloged component) — no bespoke
  install code was added.

## SbomReport and the SBOM Security Center

`values.yaml` sets `operator.sbomGenerationEnabled: true` explicitly, so
trivy-operator also publishes an `SbomReport` CR
(`sbomreports.aquasecurity.github.io`) per scanned workload image. Its
`report.components` field holds a CycloneDX BOM.

The admin-only **SBOM Security Center** (Management → Security, backend
`/api/sbom`, `backend/app/api/sbom.py`) imports these CRs, one document per
unique image, recording the namespaces each image was seen in. The import is
the "Import cluster workloads" action and returns 409 if trivy-operator isn't
installed. The center can also generate SBOMs for images in the platform
registry (the backend image bundles a pinned `trivy` binary) and accept
CycloneDX/SPDX JSON uploads (20 MB max). Every component is matched against
OSV.dev. For each vulnerable package it recommends a fixed version that has
been re-checked against OSV and the package registry (PyPI / npm / Go proxy /
crates.io). Distro packages stay unverified ("rebuild on an updated base
image"). Vulnerability matching needs outbound access to `SBOM_OSV_API_URL`.
Without it (no outbound access), documents end in `status=error` with a readable
message. All `SBOM_*` settings live in `backend/app/config.py`.

**Automatic scan.** Every `SBOM_AUTO_SCAN_INTERVAL_HOURS` (default `6`; `0`
turns the schedule off) the backend runs a full scan
(`backend/app/services/sbom_scheduler.py`). It re-imports cluster SbomReports
when trivy-operator is installed, regenerates SBOMs for registry images on the
mutable `latest` tag, then re-checks every product against OSV with its caches
cleared. The page's scan bar shows the last run, the next run, how many
advisories are new since the previous run, and a **Run scan now** button
(`POST /api/sbom/scan`, 409 if a scan is already running; `GET /api/sbom/scan`
returns the state). All uvicorn workers run the scheduler loop. The single
`sbom_scan_state` row is the lock: only the worker whose conditional UPDATE
flips it to `running` does the scan. A claim with no heartbeat for 30 minutes
counts as crashed and can be re-claimed.

## Leaked credentials

The SBOM Security Center also finds leaked credentials and attaches them to the
same products (`backend/app/services/sbom_secrets.py`). It has four sources:

- **Registry images.** Every registry SBOM generation also runs
  `trivy image --scanners secret` with the same image ref and creds. If the
  secret scan fails, the SBOM still completes, and the product records
  `secrets_status=error`.
- **Cluster workloads.** The cluster import also reads trivy-operator
  `ExposedSecretReport` CRs. trivy-operator's exposed-secret scanner is on by
  default and `values.yaml` doesn't turn it off.
- **Cluster configuration.** A native scanner (no trivy) checks pod env
  literals (not `valueFrom`) and ConfigMap data in every namespace except
  `kube-system`/`kube-public`. It creates one `cluster-config` product per
  namespace. Run it with **Scan cluster configuration**
  (`POST /api/sbom/cluster/config-scan`, 409 with no cluster).
- **Uploaded reports.** Trivy `--scanners secret -f json` or Gitleaks JSON
  (`POST /api/sbom/secrets/upload`, 20 MB max). This is how CI or a source-code
  scan feeds the center.

The raw secret value is never stored, logged or returned. Only a masked preview
(`AKIA********`) and a fingerprint (a SHA-256 over source, product, location,
rule and the value's hash) are kept, and uploaded report files aren't written
to disk. Findings are listed at `GET /api/sbom/secrets`. An admin can ignore a
fingerprint with a reason (`POST`/`DELETE /api/sbom/secrets/{fingerprint}/ignore`).
Ignores persist across scans, and ignored findings drop out of counts and
`/summary`. The full scan runs the ExposedSecretReport import, the cluster-config
scan and the registry secret scans, and reports `new_secrets`.

## Kubernetes permissions & isolation

The Security Center's "Kubernetes" tab is admin-only. Its routes are under
`/api/security-audit`, which has a router-level `require_admin` and is not in
the viewer allowlist. The static checks live in
`backend/app/services/k8s_posture_service.py`. They only list and get, and they
group findings into four areas:

- **permissions**: subjects bound to cluster-admin, bound or unused wildcard
  roles, Secret read access, privilege escalation (escalate/bind/impersonate,
  pods/exec, serviceaccounts/token, nodes/proxy), workloads running as a bound
  `default` ServiceAccount, and API tokens mounted but never used.
- **workloads**: privileged containers, host namespaces, hostPath mounts,
  dangerous capabilities, root, privilege escalation, missing limits and
  writable root filesystems. Pods are deduplicated by owner (ReplicaSet to
  Deployment, Job to CronJob).
- **exposure**: LoadBalancer and NodePort Services, routes to admin or model
  endpoints (Ingress and, if the CRDs exist, Gateway API HTTPRoute/Gateway), and
  public routes without TLS.
- **network**: namespaces with no NetworkPolicy, namespaces without a
  default-deny ingress policy, rules that admit every namespace, and pods no
  policy selects.

`kube-system`, `kube-public` and `kube-node-lease`, plus `system:` subjects and
roles, are skipped unless `?include_system=true` is set.
`GET /posture` is cached for 60 s. An admin can accept a finding as an expected
risk (`POST`/`DELETE /posture/{fingerprint}/accept`). Accepted findings stay in
the list but don't count in the summary. `k8s_posture_service.snapshot(db)`
saves a result to `k8s_posture_snapshots` (the last 10 are kept) and reports
how many findings are new since the previous snapshot.

The **connectivity test** (`POST`/`GET /connectivity-test`, in
`k8s_netprobe_service.py`) checks whether the CNI actually enforces
NetworkPolicies. It is manual only, admin only, and only one test runs at a time
(an in-process lock plus the `k8s_netprobe_state` row). Each run:

1. Creates two temporary namespaces, `weaverai-netprobe-(src|dst)-<6 chars>`,
   labelled `app.kubernetes.io/managed-by=weaverai-netprobe` with PSA
   `restricted`.
2. Confirms that a probe pod can reach a busybox httpd canary.
3. Applies a default-deny ingress policy and confirms the canary is now
   blocked. The verdict is `enforced`, `not_enforced` or `inconclusive`.
4. TCP-probes up to `K8S_NETPROBE_MAX_TARGETS` (default 60) ClusterIP Service
   ports and compares each result with a simplified policy evaluation (`leak`,
   `ok` or `blocked_unexpectedly`).

The probe script is a fixed constant that reads validated `host port` lines from
a ConfigMap. The pods run as non-root with a read-only root filesystem, all
capabilities dropped, no ServiceAccount token, small limits and a 300 s
deadline. The namespaces are deleted when the run finishes. Leftovers older
than 30 min are swept at startup and before each run, but only when a namespace
has both the label and the name pattern. The image is `K8S_NETPROBE_IMAGE`
(default `weaverai-registry.local/busybox:1.36`, which needs `httpd` and
`nc -z`). The overall timeout is `K8S_NETPROBE_TIMEOUT_SEC` (default 300). The
latest completed run adds `cni-not-enforcing`, `np-leak` and
`np-cross-namespace` findings to the posture.

## See also

- [ui-monitoring.md](ui-monitoring.md) — `kube-prometheus-stack` and
  `metrics-server`, the monitoring counterparts installed alongside this
  category for the Assistant's `cluster_monitoring` tool domain.
- [overview.md](overview.md) for the pipeline/category schema and install flow.
