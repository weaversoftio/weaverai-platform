---
name: helm-values-review
description: Use when reviewing or editing a Helm values.yaml before installing or upgrading a chart, especially on the WeaverAI platform catalog. Covers the checks that actually cause production incidents — resources, storage, probes, secrets, and image pinning.
license: Apache-2.0
metadata:
  version: 0.1.0
---

# Reviewing a Helm values.yaml

Review in this order. The first three cause most real outages; the rest are
correctness issues that surface later.

## 1. Resources

Every container needs a memory limit. A pod without one is a cluster-wide
availability risk, not just its own problem — it can evict its neighbours.

```yaml
resources:
  requests: { cpu: 100m, memory: 256Mi }
  limits:   { memory: 512Mi }          # cpu limit usually omitted on purpose
```

Two specifics worth insisting on:

- **Always set a memory limit.** Unbounded memory is how a single leak takes a
  node down.
- **Usually omit the CPU limit.** CPU is compressible: a limit throttles the
  container rather than protecting anything, and it commonly makes latency
  worse under load. Set requests so the scheduler places the pod correctly.

Flag `requests` that equal `limits` for memory only if the workload is bursty;
Guaranteed QoS is a deliberate choice, not automatically wrong.

## 2. Persistence

```yaml
persistence:
  enabled: true
  size: 10Gi
  storageClass: ""      # "" = cluster default
```

Check three things:

- `enabled: false` on anything stateful. This is the single most common
  data-loss setting in a catalog chart — state lives in the container and is
  gone on the next restart. Verify against what the app actually stores.
- A `storageClass` that does not exist on the target cluster. The PVC will sit
  `Pending` forever with no obvious error. Confirm with
  `kubectl get storageclass`.
- Access mode versus replicas. `ReadWriteOnce` with `replicas > 1` will not
  schedule past the first pod on most provisioners.

## 3. Probes

```yaml
livenessProbe:
  initialDelaySeconds: 30
  periodSeconds: 10
readinessProbe:
  initialDelaySeconds: 5
```

The failure mode to look for is a liveness probe whose `initialDelaySeconds`
is shorter than real startup time: the app gets killed mid-boot, forever, and
it looks exactly like a crash loop. If startup is slow or variable, prefer a
`startupProbe` and keep liveness lenient.

Liveness should test that the process is wedged, not that its dependencies are
up. A liveness probe that checks the database restarts your app during a
database blip, turning a partial outage into a total one.

## 4. Secrets

No secret values in `values.yaml` — it goes into git and into
`helm get values` for anyone with read access. Reference an existing Secret:

```yaml
existingSecret: my-app-credentials
```

On this platform, catalog pipelines pass sensitive values as `vars` marked
`sensitive: true` and substitute them at install time. See
`references/weaverai-conventions.md`.

## 5. Images

```yaml
image:
  repository: registry.example.com/org/app
  tag: "1.4.2"          # never "latest"
  pullPolicy: IfNotPresent
```

`latest` makes deployments unreproducible and silently changes what runs on
every pod restart. On clusters without internet access, the repository must also point at
the in-cluster registry, not a public one.

## 6. Networking

Check that `service.port` matches what the container actually listens on, and
that any Ingress/HTTPRoute hostname matches the cluster's base domain. A
mismatch here produces a healthy pod that nothing can reach.

## Reporting

Report findings as: setting, why it matters here, and the concrete replacement
value. Separate "will break" from "worth improving" — a review where
everything is flagged equally gets ignored.
