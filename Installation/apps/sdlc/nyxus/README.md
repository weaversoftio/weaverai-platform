# NYXUS (catalog component)

An autonomous ticket-to-deploy software factory. This directory holds only the catalog packaging; the NYXUS controller source, architecture docs and runbooks live in the separate `weaverai-nyxus` repository, which is not part of this repository.

**Before installing:**
1. **Install the OpenShell component first** (`apps/sdlc/openshell`). Every agent command and every test runs in an NVIDIA OpenShell sandbox. Its README lists the cluster prerequisites: Calico with calico-apiserver, and kernel ≥ 6.2 with Landlock.
2. Create the Gitea org repos from a workstation: run `nx init --gitea`. It creates `toolkit`, `factory` and `factory-state`, plus a private holdout repo, and protects their branches.
3. Create a bot user (for example `nyxus-bot`) in the org's `bots` team (Write, all repositories) and give it a token.
4. Push these images to Zot. Both are listed in `values.yaml`:
   - `weaverai-registry.local/nyxus:<tag>` (the controller);
   - `nyxus-sandbox@sha256:…` (the sandbox workload).

**What gets installed:**
- **A bootstrap Job first.** It is a Helm pre-install/pre-upgrade hook and runs on every install and upgrade. It is the only part that ever holds a Kubernetes token or the Keycloak admin password. Its ServiceAccount and Roles exist only while it runs (removed whether it succeeds or fails), limited to the named Secrets. The Job:
  - copies the OpenShell gateway's client TLS bundle to the supervisors and the controller;
  - creates or updates the Keycloak client `nyxus-controller` (realm role `openshell-user` only, never admin) and its Secret `nyxus-openshell-oidc`, keeping an existing secret;
  - creates the OpenShell workspace `nyxus` with the controller as a *user* member. The admin steps run as a separate client, `nyxus-bootstrap`: enabled with a fresh in-memory secret and `openshell-admin` for this run only, then disabled, its secret rotated and its roles removed, even when the run fails or is killed (and again at the start of the next run);
  - verifies the result.

  If it fails, the install or upgrade stops, the running release is untouched, and the Job's log says why: `kubectl -n nyxus logs job/nyxus-nyxus-openshell-bootstrap`.
- **Namespace `nyxus`:**
  - the controller (Deployment, 1 replica, Recreate), with no Kubernetes API token and no RBAC;
  - a workspace PVC;
  - the `nyxus-api` Service (8088);
  - a Secret with the gateway key and the **bot** Gitea token. The human token is never included.
- **Namespace `nyxus-sandbox`** (created by the pipeline, then adopted by the release):
  - Pod Security `restricted`, a deny-all NetworkPolicy, a ResourceQuota and a LimitRange;
  - the supervisor-egress NetworkPolicy;
  - cluster-wide, a Calico `GlobalNetworkPolicy` that bounds supervisor egress to the gateway, DNS and their own workload.

Each sandbox has 500m CPU and 1 GiB of memory (sized for a single-node cluster), no network and no credentials.

**Rollback to the pod backend:** set `sandbox.backend: pod` in the values and Reinstall. The pod RBAC is rendered again. Sandboxes are disposable and tickets resume from git.

**Uninstall:** uninstall this component before OpenShell. A pre-delete hook Job runs first (`python -m nyxus.openshell_bootstrap --uninstall`):
- it removes the controller's membership of the workspace `nyxus` (best effort; the workspace and its data stay);
- it disables the Keycloak clients `nyxus-controller` and `nyxus-bootstrap` and rotates their secrets (the clients stay, disabled: a Reinstall re-enables them);
- it deletes the Secrets `nyxus-openshell-oidc` and `nyxus-openshell-tls` (`nyxus`) and `openshell-client-tls` (`nyxus-sandbox`).

If that hook fails, the uninstall stops and `kubectl -n nyxus logs job/nyxus-nyxus-openshell-bootstrap-uninstall` names the failed step. Finish it by hand (see the kill-switch runbook in the NYXUS repository), then uninstall again. The pipeline's last step deletes, by name, any bootstrap hook RBAC that a killed helm client left behind (`bootstrap-rbac-cleanup.yaml`). Delete the two disabled Keycloak clients by hand if the removal is final.

`has_ui: true`: the platform shows nyxus-api in its sandboxed iframe through the HTTPRoute. The pipeline removes `X-Frame-Options` at the gateway; nyxus-api's own Content-Security-Policy `frame-ancestors` (the exact platform origin, chart `nyxusApi.frameAncestors`) is the only framing control. Sign-in opens in a popup (the platform passes nothing to the app). The `nyxus` Keycloak client (client-jwt, PKCE, back-channel logout, the single redirect URI `https://<HTTPROUTE_HOSTNAME>/auth/callback`) is made by hand, by design: from the NYXUS repository run `python deploy/keycloak/nyxus_identity.py --apply` (idempotent). The pipeline has no `keycloak_register_client` step because that step is a client-secret pattern and could overwrite the client-jwt client.

**No webhooks.** NYXUS exposes no inbound webhook route: it polls Gitea (reconcile interval 60 s), so nothing needs to reach it except the browser path through the gateway.

**Groups.** Access is by the four Keycloak groups `nyxus-*`. The platform does not create them. They are made at install by `deploy/keycloak/nyxus_identity.py` or by the keycloak-user-permissions skill; add users to them in Keycloak. A user in none of them cannot sign in.
