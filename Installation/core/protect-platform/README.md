# Protect platform (deny-delete)

Stops users and automated agents from deleting **main platform resources**, **core Helm
releases**, and **labeled PVCs** — even when they hold a broad kube credential
(Headlamp, stolen `cluster-admin` token, open-terminal SA, etc.).

Kubernetes RBAC alone cannot deny a verb that `cluster-admin` already grants, so
this package combines:

| Piece | What it does |
|---|---|
| `weaverai-agent-no-delete` ClusterRole | Least-privilege role for agents/users: get/list/watch (+ limited create/update), **no delete** on PVCs, secrets, or deployments |
| `ValidatingAdmissionPolicy` `weaverai-deny-delete-protected` | Denies `DELETE` on objects labeled `weaverai.io/protected=true`, core Helm release secrets (`helm.sh/release.v1` for weaverai/keycloak/gateway/…), and protected namespaces |
| `weaverai-breakglass` SA | Only caller exempt from the admission policy (besides `system:masters`) |

Open Terminal was also narrowed: cluster-wide **delete** on PVC/secrets was
removed; delete is Role-scoped to `platform` only. Labeled
platform PVCs remain blocked by admission.

## Install

```bash
bash Installation/core/protect-platform/install.sh
```

Requires Kubernetes **1.28+** (ValidatingAdmissionPolicy). Safe to re-run.

`Installation/core/weaverai/install.sh` applies it automatically at the end of
a platform install (non-fatal). To skip it:

```bash
PROTECT_PLATFORM=false bash Installation/core/weaverai/install.sh
```

## Bind an agent/user without delete

```bash
kubectl create clusterrolebinding my-agent-no-delete \
  --clusterrole=weaverai-agent-no-delete \
  --serviceaccount=my-ns:my-agent
```

Prefer this over `cluster-admin` / Headlamp's full-admin role for day-to-day
agent or developer access.

## Protect additional resources

```bash
kubectl label pvc <name> -n platform weaverai.io/protected=true
kubectl label deploy <name> -n platform weaverai.io/protected=true
```

Re-label core objects anytime:

```bash
bash Installation/core/protect-platform/label-core-resources.sh
```

## Allow a one-off delete

```bash
# Option A — break-glass SA (admission exempt)
kubectl delete pvc <name> -n platform \
  --as=system:serviceaccount:platform:weaverai-breakglass

# Option B — mark deletable (after clearing protected if set)
kubectl label pvc <name> -n platform weaverai.io/protected-
kubectl label pvc <name> -n platform weaverai.io/deletable=true
kubectl delete pvc <name> -n platform
```

## What stays deletable

- Catalog / app Helm releases that are **not** in the core-release name list
  (so platform UI / AppPilot uninstall of installed apps still works via
  `weaverai-platform-self`)
- Unlabeled PVCs (open-terminal sandbox volumes, most app data volumes)
- Resources outside the protected namespace list, unless they carry
  `weaverai.io/protected=true`

## Core Helm releases blocked from uninstall

Secret names starting with:

- `sh.helm.release.v1.weaverai-platform.`
- `sh.helm.release.v1.keycloak.`
- `sh.helm.release.v1.nginx-gateway-fabric.`
- `sh.helm.release.v1.metallb.`
- `sh.helm.release.v1.mayastor.`
- `sh.helm.release.v1.localpv-provisioner.`
- `sh.helm.release.v1.zot.`

Edit `manifests/deny-delete-policy.yaml` to extend that list.

## Operating rules for operators and automated agents

Anything that acts on the cluster on someone's behalf — the Platform Assistant,
MCP clients, AppPilot, Open Terminal sandboxes, or a human with a broad
credential — should follow these rules. If unsure whether something is
protected, treat it as protected.

**Do not, unless a break-glass operation was explicitly requested:**

- `kubectl delete` namespaces, PVCs or workloads in `platform`, `kube-system`,
  `metallb`, `mayastor` or the gateway namespace
- `helm uninstall` a core release (`weaverai-platform`, `keycloak`,
  `nginx-gateway-fabric`, `metallb`, `mayastor`, `localpv-provisioner`, `zot`)
- delete or wipe Deployments/StatefulSets/Services/PVCs labeled
  `weaverai.io/protected=true` (backend data, catalog volume, Keycloak,
  open-terminal orchestrator data, ...)
- remove or weaken the `weaverai-deny-delete-protected` ValidatingAdmissionPolicy
  or its binding
- rebind an identity to `cluster-admin` / Headlamp-admin to work around the policy

**Always fine:**

- read-only access (`kubectl get/describe/logs`, `helm status/list/get`)
- installing/uninstalling catalog apps (through the platform UI or non-core Helm releases)
- creating/updating resources in sandbox namespaces the user owns, without touching
  protected labels or core releases
- using the `weaverai-agent-no-delete` ClusterRole for in-cluster identities

**Recognizing protected objects:**

| Signal | Meaning |
|---|---|
| Label `weaverai.io/protected=true` | Admission denies DELETE for non-break-glass callers |
| Secret type `helm.sh/release.v1` with a core release name prefix | Core Helm uninstall blocked |
| Namespace `platform` or another protected infra namespace | Do not delete the namespace |
| Error text mentioning `weaverai protect-platform` / `weaverai-deny-delete-protected` | The policy blocked the call |

**If a delete is denied:** do not retry with broader privileges. Confirm that a
break-glass delete is really intended, then use one of the options in
[Allow a one-off delete](#allow-a-one-off-delete) (prefer impersonating
`weaverai-breakglass` over granting lasting `cluster-admin`). Afterwards, re-run
`label-core-resources.sh` if core objects were recreated.
