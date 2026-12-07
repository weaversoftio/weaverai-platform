---
name: kubectl-triage
description: Use when a Kubernetes workload is unhealthy — pods crash-looping, stuck Pending, failing readiness, or a rollout that never completes. Provides an ordered triage procedure and the specific kubectl commands to run at each step.
license: Apache-2.0
metadata:
  version: 0.1.0
---

# Triaging an unhealthy Kubernetes workload

Work top-down. Each step narrows the cause; do not skip ahead, because a wrong
guess at step 4 usually means step 1 was never actually checked.

## 1. Establish what "unhealthy" means here

```
kubectl get pods -n <namespace> -o wide
```

Read the STATUS and RESTARTS columns before anything else. The status name is
the single most informative signal you will get, and it selects which branch
below applies:

| STATUS | Go to |
|---|---|
| `Pending` | §2 Scheduling |
| `CrashLoopBackOff`, `Error` | §3 The container itself |
| `ImagePullBackOff`, `ErrImagePull` | §4 Image and registry |
| `Running` but not `READY` | §5 Probes |
| `Terminating` (stuck) | §6 Finalizers |

## 2. Pending — the pod was never scheduled

```
kubectl describe pod <pod> -n <namespace>
```

Read the Events at the bottom. Scheduling failures always say why:
`Insufficient cpu` / `Insufficient memory`, `node(s) had untolerated taint`,
`no nodes available`, or `pod has unbound immediate PersistentVolumeClaims`.

For the PVC case, check the claim and its StorageClass:

```
kubectl get pvc -n <namespace>
kubectl get storageclass
```

A PVC stuck in `Pending` with no events usually means the StorageClass name
does not exist, or its provisioner has no capacity.

## 3. CrashLoopBackOff — it starts and dies

Current logs show the container that is running now. That is rarely the one
that crashed — you want the previous one:

```
kubectl logs <pod> -n <namespace> --previous --tail=200
```

If the pod has several containers, name it explicitly with `-c <container>`.
Check the exit code too:

```
kubectl get pod <pod> -n <namespace> -o jsonpath='{.status.containerStatuses[*].lastState.terminated.exitCode}'
```

`137` is a SIGKILL — almost always an OOMKill, so raise the memory limit.
`139` is a segfault. `1` or `2` is the application exiting on its own; the
logs will say why. See `references/exit-codes.md`.

## 4. Image pull failures

```
kubectl describe pod <pod> -n <namespace> | grep -A5 Events
```

Distinguish three cases: the tag genuinely does not exist, the registry needs
credentials (`unauthorized`, `authentication required`), or the node cannot
reach the registry (`dial tcp`, i/o timeout). Only the second is fixed with an
imagePullSecret:

```
kubectl get serviceaccount default -n <namespace> -o yaml
```

## 5. Running but never Ready

The container is alive and the readiness probe is failing. Get the probe's
definition, then reproduce it from inside the pod:

```
kubectl get pod <pod> -n <namespace> -o jsonpath='{.spec.containers[0].readinessProbe}'
kubectl exec -n <namespace> <pod> -- wget -qO- localhost:<port><path>
```

If the probe passes by hand but fails for the kubelet, the usual causes are
too short an `initialDelaySeconds` for a slow-starting app, or the app binding
`127.0.0.1` instead of `0.0.0.0`.

## 6. Stuck Terminating

Nearly always a finalizer waiting on something that will never happen:

```
kubectl get pod <pod> -n <namespace> -o jsonpath='{.metadata.finalizers}'
```

Force-deleting hides the cause rather than fixing it. Identify the controller
that owns the finalizer first; remove it by hand only once you know what it
was waiting for.

## Reporting

State the branch you landed in, the evidence (the exact event or log line),
and the specific fix. "The pod is broken" is not a diagnosis; "OOMKilled at
exit 137 with a 256Mi limit against ~400Mi RSS, so raise the limit" is.
