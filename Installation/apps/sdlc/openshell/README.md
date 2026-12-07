# OpenShell (catalog component)

[NVIDIA OpenShell](https://github.com/NVIDIA/OpenShell) (Apache-2.0) is the sandbox runtime NYXUS runs every agent command, gate and hidden test in. Each ticket gets its own sandbox:
- Landlock and seccomp confine the process tree to `/sandbox` and `/tmp`.
- A supervisor pod mediates all egress (deny-all by default).
- Every decision is logged as an OCSF record.

The gateway is reached over gRPC with TLS, mTLS and Keycloak OIDC.

**What it installs:**

| Step | What | Where |
|---|---|---|
| 1 | Namespace `openshell`: Pod Security `enforce=baseline`, with `warn`/`audit` set to `restricted`. Baseline is needed because the chart's certgen Job and StatefulSet are not `restricted` in 0.1.2 (upstream #3215). | cluster |
| 2 | Namespace `nyxus-sandbox`: PSA `restricted`, carrying the NYXUS release's Helm ownership so that release adopts it. | cluster |
| 3 | Agent Sandbox v1.0.4: the CRD `sandboxes.agents.x-k8s.io` and its controller. The controller image is pinned by digest from Zot and hardened (non-root, read-only root, capabilities dropped, resources set). | cluster-scoped + `agent-sandbox-system` |
| 4 | The OpenShell gateway 0.1.2, from the vendored chart `chart-0.1.2.tgz` (never fetched from the internet). It runs with TLS plus mTLS (certgen), Keycloak OIDC, telemetry off and `fail_closed` policy validation. Images come from Zot, pinned by digest. | `openshell` |

**Prerequisites:**
- **Calico with calico-apiserver** (the `projectcalico.org/v3` API). The NYXUS chart adds a `GlobalNetworkPolicy` that bounds supervisor egress. OpenShell 0.1.2 gives supervisors an allow-all NetworkPolicy that Kubernetes policies cannot narrow, so Calico is needed to close it.
- **Every node that runs sandboxes has kernel ≥ 6.2 with Landlock enabled**, ABI ≥ 3.
- Kubernetes ≥ 1.30, and a default StorageClass (or set `STORAGE_CLASS`) for the per-sandbox workspace PVCs.
- Keycloak in `platform`, with realm `weaverai`. `KEYCLOAK_ISSUER_URL` must be the realm's public URL, which is the `iss` of its tokens.
- These images in Zot. They are listed in `values.yaml` under `waipMirror.images` and must keep **the same digests**, because pods pull by digest:
  - `nvidia/openshell/{gateway,supervisor,sandbox}:0.1.2`
  - `agent-sandbox/agent-sandbox-controller:v1.0.4`
  - `nyxus-sandbox`

**Install order:**
1. **Install OpenShell first** (this component).
2. **Then install NYXUS.** Its chart runs a one-time-admin bootstrap Job on every install and upgrade: a Helm pre-install/pre-upgrade hook, `python -m nyxus.openshell_bootstrap`. The Job:
   - copies this gateway's client TLS bundle (`openshell/openshell-client-tls`) to the supervisors (`nyxus-sandbox/openshell-client-tls`) and to the controller;
   - creates the Keycloak realm roles `openshell-user`/`openshell-admin` and the confidential client `nyxus-controller` (`openshell-user` only; it is never an admin), and stores the client's secret;
   - enables a separate client, `nyxus-bootstrap`, with a fresh in-memory secret and `openshell-admin` for this run only; as that client it creates the workspace `nyxus` and adds the controller as a *user* member (read back and checked); then it disables the bootstrap client, rotates its secret and removes its roles, even when the run fails or is killed;
   - verifies the result (the controller's token has no admin role, the bootstrap client is disabled).

   On uninstall, a pre-delete hook (`--uninstall`) disables both clients, removes the controller's membership and deletes the copied Secrets; the workspace and its data stay.

   Nothing in this component needs a manual step.

The two components must agree on four values:
- `SANDBOX_NAMESPACE`
- `KEYCLOAK_ISSUER_URL`
- the gateway namespace and release name (both `openshell`, which the NYXUS values expect)
- the workspace PVC size (`workspaceDefaultStorageSize` = NYXUS `openshell.workspaceSizeGi`)

**Upgrades and rotation:**
- If the gateway's TLS bundle is ever regenerated (for example, the `openshell-client-tls` Secret was deleted and certgen ran again), **upgrade (Reinstall) NYXUS**. Its pre-upgrade Job re-syncs both copies and restarts the controller.

**Uninstall order:**
1. **Uninstall NYXUS first.** Its release owns `nyxus-sandbox` and the sandboxes in it. It leaves behind the Secrets its Job created in `nyxus` and the Keycloak client; delete those by hand if the removal is final.
2. **Then uninstall this component.** That removes the gateway release.
3. Kept on purpose:
   - Namespace `openshell`, with the chart's `openshell-credential-storage-key-encryption-key` Secret (`resource-policy: keep`) and the gateway's SQLite PVC. Delete the namespace when the removal is final.
   - The Agent Sandbox CRD and controller. They are cluster-scoped, and deleting the CRD deletes every `Sandbox` object. Remove them with `kubectl delete -f agent-sandbox-v1.0.4.yaml` when nothing else uses them.

`has_ui: false`. `auto_install: false`: install it on purpose, as the step before NYXUS.
