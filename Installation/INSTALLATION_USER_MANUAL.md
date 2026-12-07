# WeaverAI Platform — Installation User Manual

This document describes how to install the **WeaverAI core platform** on an existing Kubernetes cluster using the interactive installer and optional application bundles.

---

## 0. New VM setup (kubeadm + registry)

If you are starting from a **bare VM with no Kubernetes**, bootstrap a single-node kubeadm cluster before running the WeaverAI installer.

### 0.1 Install kubeadm k8s

```bash
# On the target VM
bash Installation/install-k8s.sh        # Debian/Ubuntu (apt)
```

Installs containerd + kubeadm + flannel and writes kubeconfig to `~/.kube/config`.

Verify:

```bash
kubectl get nodes
```

### 0.2 Install prerequisites

```bash
# helm (required by WeaverAI installer)
curl https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
```

---

## 1. What you are installing

The **core installer** deploys the minimal WeaverAI stack from a **Core Apps Bundle**. The bundle contains core components, each with Helm charts and (for registry modes other than InternetAccess) container images:

| Component   | Purpose |
|------------|---------|
| **metalb** | Optional Layer-2 load balancer for `Service` type `LoadBalancer` |
| **gateway** | Optional Gateway API fabric and HTTP routing |
| **keycloak** | Optional Keycloak SSO (requires Gateway); configures WeaverAI OIDC |
| **mayastore** | Optional Mayastor-based persistent storage |
| **weaverai** | WeaverAI platform (frontend, backend, routes) — always installed when you complete the flow |

An **Apps Bundle** (separate archive) adds catalog applications to an already-running backend. It can be supplied during core install or installed later with a dedicated script.

---

## 2. Prerequisites

### 2.1 Cluster and workstation

- A working **Kubernetes** cluster.
- **`kubectl`** configured and able to reach the cluster (`kubectl cluster-info` succeeds).
- **`helm`** (used to render charts and install releases).

### 2.2 Registry and images

- **`docker`** is required when **not** using **InternetAccess** registry mode (images are loaded from `image.tar` and pushed to your registry).

### 2.3 Deliverables you need

1. **Core Apps Bundle** — a directory or a `.tar.gz` / `.tgz` archive containing `metalb/`, `gateway/`, `keycloak/`, `mayastore/`, `lvmlocalpv/`, `weaverai/`, each with `install.sh`, `values.yaml`, at least one chart `.tgz`, and (for Zot / YourRegistry modes) `image.tar`. The archive may unpack to a top-level folder named `CoreBundle` or another folder that contains those subfolders.
2. Optionally **Apps Bundle** — a `.tar.gz` with application definitions and `image.tar` archives (see [Section 8](#8-apps-bundle-after-core-install)). The bundle includes `gpu-operator/` for NVIDIA GPU support.
3. **`CoreBundle.tar.gz`**: ~1.5 GB. **`AppsBundle.tar.gz`** (with GPU): ~15+ GB.

### 2.4 Privileged operations (when applicable)

- **Zot registry mode:** Installing Zot on the current machine typically requires **root** or **`sudo`**.
- **Private registry CA:** Installing trust under `/etc/docker/certs.d` and containerd hosts may require **root**.
- If you run without root, the installer prints commands to run manually.

---

## 3. How to obtain the installer

**From the repository:**

```bash
bash /path/to/Installation/core/install.sh
```

**Packaged self-extracting installer:**  
Build `Installation/dist/Installation` with `Installation/create-installation.sh`. That single executable unpacks to a temporary directory and runs `core/install.sh`. Run it like any shell script:

```bash
chmod +x Installation
./Installation
```

Optional arguments (see [Section 5](#5-command-line-options)) apply the same way to both entry points.

---

## 4. Installation workflow (high level)

The installer runs in two distinct phases.

**Phase 1 — questions.** All configuration is collected up front, one question at a time
(registry mode, optional infra, hostnames, paths, storage). Nothing is installed while you
answer. Type **`b`** at any question to go back to the previous one; questions that do not
apply to your choices are skipped in both directions. Cross-field problems (for example a
platform hostname the Gateway wildcard does not cover) send you straight back to the question
at fault instead of aborting. A summary is shown before anything happens.

**Phase 2 — execution.** Named steps run in order:

1. Resolve and validate the Core bundle; preflight tooling and cluster connectivity.
2. Registry setup — install/seed Zot, or configure trust and log in to your registry.
3. Stage component manifests; push images (only when there is something to push, see
   [Section 6.1](#61-registry-mode)).
4. Components in dependency order: **MetalLB → Gateway → Keycloak → storage → WeaverAI**
   (skipped components are omitted).
5. Wait for the WeaverAI backend PVC, backend deployment, and frontend deployment.
6. If an Apps Bundle path was provided, **`AppsBundle_installer.sh`** syncs the catalog and
   pushes app images.

If a step fails the installer does **not** exit. It prints the error and offers:

| Choice | Effect |
|--------|--------|
| `r` | Retry the step (default). Fix the problem in another terminal, then retry. |
| `s` | Skip the step and continue — for things you have already done by hand. Skipped steps are listed as **DEGRADED** in the final report. |
| `w` | Go back to the questions, then resume. Only the steps actually affected by what you changed are re-run (see below). |
| `l` | Show more of the failed step's output. |
| `v` | Open the full install log. |
| `a` | Abort. |

Progress is kept **for the duration of the run** — retrying or going back to the questions
never repeats work that already succeeded. Quitting the installer discards that progress, so
a fresh run starts from the beginning.

When you go back and change an answer, the installer re-runs the earliest step whose inputs
changed and everything after it, and prints exactly which steps were reset. Changing a
cluster display name re-runs only the WeaverAI install; changing the registry host re-runs
registry setup, staging, pushes and all component installs. Component installs are all
`helm upgrade --install`, so re-running them is safe.

Components that were installed and then de-selected are **reported, never removed** — the
installer prints the `helm uninstall` command and leaves the decision to you.

### 4.1 Install log

Every run writes a full transcript to the first writable of `/var/log/weaverai`,
`$HOME/.weaverai`, `$PWD`, `/tmp` (override with `--log-dir`). The path is printed at the
start, on every failure, and in the final report. The log keeps its colour codes, so read it
with `less -R`. The last 20 logs are kept.

Note the log is deliberately **not** written next to the installer: the self-extracting
`Installation` file unpacks into a temporary directory that is deleted the moment it exits.
The answer file (`install-answers.env`) is written to the same log directory for the same
reason.

---

## 5. Command-line options

| Option | Meaning |
|--------|---------|
| `--validate-only` | Ask the questions and run the bundle/preflight checks, then stop. Installs nothing. |
| `--apps-bundle <path>` | Apps Bundle archive path (skips the prompt for it). Legacy: the AppsBundle carries app images + configs. |
| `--apps-configs <path>` | Directory of app configs (the `apps/` tree shipped next to a ZotBundle: `pipeline.yaml` + charts + values). Zot mode then syncs the catalog straight from it, verifying each chart image is served by the registry. Takes precedence over `--apps-bundle`. |
| `--zot-bundle <path>` | Prebuilt **ZotBundle** — a `.tar.gz` or an extracted directory — whose images are already inside it. Zot mode then needs no `docker` on the target and pushes nothing. See [Section 6.1](#61-registry-mode). |
| `--use-answers` | Treat the answer file as final: skip questions it already answers instead of offering them as editable defaults. For unattended re-runs. |
| `--log-dir <path>` | Where to write the install log and answer file. |
| `-h`, `--help` | Show short usage. |

Example:

```bash
./Installation --validate-only
./Installation --apps-bundle /opt/bundles/AppsBundle.tar.gz
./Installation --zot-bundle /opt/bundles/ZotBundle.tar.gz --log-dir /var/log/weaverai
# Images in the ZotBundle, app configs in the sibling apps/ folder
./Installation --zot-bundle /delivery/zot --apps-configs /delivery/apps
```

### 5.1 Answer file

Your answers are saved to `install-answers.env` in the log directory and **pre-fill** the
prompts on the next run — press Enter to accept each one. That is what makes going back cheap.
Edit the file to change the offered defaults, or pass `--use-answers` to skip answered
questions entirely. Secrets (the registry password) are never written to it.

---

## 6. Interactive configuration reference

### 6.1 Registry mode

You choose one of:

1. **ZotRegistry** — Uses or installs a **Zot** registry (default host prompt: `weaverai-registry.local`, or `$WEAVERAI_REGISTRY_HOST` when set — see [10.1](#101-registry-host-weaverai_registry_host)). The installer runs `install-zot.sh` from the bundle when the registry is not reachable. Containerd/Docker trust is configured from the Zot CA. Two ways to get images in:
   - **With a ZotBundle** (recommended, see below) — images are already inside the bundle as OCI layouts and are copied straight into Zot's storage. **No `docker` needed on the target and no image push at all.**
   - **Without one** — images are loaded from each component's `image.tar` and pushed with `docker`, as before. `docker` is then required.
2. **YourRegistry** — You supply host, optional TLS/CA settings, and optional `docker login` credentials. CA files can be installed for Docker and containerd when running as root. Images are loaded and pushed with `docker`, so `docker` is required.
3. **InternetAccess** — Charts pull images from the public internet; **no** `image.tar` is required in the bundle for validation, and **docker** is not required.

#### ZotBundle (pre-seeded images)

A ZotBundle is the Zot binary plus every image already laid out the way Zot stores them, so
the target host never runs `docker load`, `docker tag` or `docker push`. This removes the
slowest and most failure-prone part of a registry-based install, and removes the `docker`
dependency from the target entirely.

Build it on the packaging machine (needs `skopeo`), after the Core bundle:

```bash
Installation/create-core-bundle.sh          # produces core/<component>/image.tar
Installation/create-zot-bundle.sh           # -> dist/ZotBundle.tar.gz (core images only)
```

**Core *and* every app image in one registry** — add `--with-apps`, which sweeps the whole
`Installation/apps` catalog (both `<category>/<component>/image.tar` and the standalone
`gpu-operator/image.tar`; `_shared/` is ignored):

```bash
Installation/prepare-apps-images.sh          # produces apps/<cat>/<comp>/image.tar
Installation/create-zot-bundle.sh --with-apps
```

Other ways in:

| Option | Use |
|--------|-----|
| `--with-apps` | Sweep `Installation/apps` |
| `--source-apps <dir>` | Sweep a different catalog directory |
| `--apps-bundle <file.tar.gz>` | Harvest the `image.tar` members out of an already-built AppsBundle (repeatable). Only those members are extracted, so a 12 GB bundle is not unpacked in full. |
| `--no-core` | Apps-only bundle |
| `--image-tar <file>` | One extra docker-save archive (repeatable) |

Images shared between components are stored once — the bundle deduplicates by repository and
tag.

**Shipping the app configs alongside the zot** — add `--with-app-configs` to also carry the
catalog configs (each component's `pipeline.yaml`, chart `.tgz` and `values.yaml`, minus
`image.tar`) in the same delivery as an `apps/` tree:

```bash
Installation/create-zot-bundle.sh --with-apps --with-app-configs
# -> dist/ZotBundle.tar.gz  (contains ZotBundle/ with all images + apps/ with the configs)
```

On the target, unpack the archive:

```bash
mkdir -p /delivery && tar -xzf ZotBundle.tar.gz -C /delivery
./Installation --zot-bundle /delivery/ZotBundle --apps-configs /delivery/apps
```

With a `--with-apps` bundle the **whole** install — core *and* apps — needs no `docker` on the
target. `AppsBundle_installer.sh` checks each component's images against the registry first
(`HEAD /v2/<repo>/manifests/<tag>`) and skips the `docker load`/`tag`/`push` cycle entirely
when they are already served; `docker` is only required if something genuinely still has to be
pushed. The check is per component and conservative: **all** of a component's images must be
present before its push is skipped, and if the registry cannot be reached the installer pushes
as before.

In **configs-folder mode** (`--apps-configs`, or pointing `AppsBundle_installer.sh` at a plain
folder) nothing is pushed at all: the zot is the only image source, so each selected component's
chart is rendered with `helm template` and every resulting image is checked against the
registry. Missing images produce a **warning**, the configs are still synced, and the summary
lists them and fails the step so you can review. You pick which apps to sync with an
interactive checklist (blank = all; `APPS_SELECT=all` skips the prompt).

Then on the target:

```bash
./Installation --zot-bundle /path/to/ZotBundle.tar.gz
```

The installer copies the layouts into Zot's storage root, then verifies that **every**
`repo:tag` listed in the bundle's `manifest.txt` is actually served by the registry before
continuing — so a truncated or mismatched bundle fails immediately, not later as
`ImagePullBackOff`.

Re-running is safe: if Zot is already installed and trusted, the step short-circuits. If an
existing CA and certificate are present and valid, the Zot installer **asks** before
regenerating them, because a new CA silently invalidates every client that already trusts the
registry (this host's trust store, `/etc/docker/certs.d`, containerd, and any other node).
Set `ZOT_FORCE_REGEN=true` to regenerate without being asked.

### 6.2 Optional infrastructure

- **MetalLB** — Answer **Yes** only if the cluster has no other way to satisfy `LoadBalancer` services and you can dedicate an IP range on the L2 network (you will enter a range such as `192.0.2.50-192.0.2.80`).
- **Gateway-Fabric** — Answer **Yes** if you need the installer to deploy the gateway stack; answer **No** if Gateway API / HTTPRoute is already provided.
- **Mayastor** — Answer **Yes** for Mayastor-backed storage; answer **No** if storage classes and PVCs are already satisfied elsewhere.

Hostnames are asked first, because later questions default from them:

- **Platform hostname** — UI host (e.g. `platform.example.com`).
- **API hostname** — API host (e.g. `api.platform.example.com`).
- **Cluster display name** — Shown in the UI; defaults to the first label of the platform hostname.

- **Keycloak (optional)** — When enabled, Gateway is required and is switched on for you. You set a **Keycloak hostname** (default `auth.<platform-host>`). The installer deploys Keycloak, creates the `weaverai` realm, and configures WeaverAI for SSO. The login page offers **Sign in with SSO** and **Sign in locally** (bootstrap admin always available via local login unless disabled).

If Gateway is enabled (directly or via Keycloak):

- **Gateway wildcard hostname** (e.g. `*.example.com`) must **cover** the platform, API and Keycloak hostnames. This is validated at the end of the questions; if it does not match you are sent back to the specific hostname at fault.
- **HTTPS** — Optional; if enabled, you provide PEM certificate, private key, optional CA bundle, and a Kubernetes TLS secret name. Certificate and key paths are checked for existence and PEM shape **at the prompt**, so a wrong path is caught immediately.

### 6.3 Core Apps Bundle path

Enter a **folder path** or path to a **`.tar.gz` / `.tgz`** archive. The archive is extracted to a temporary directory; the installer looks for `CoreBundle/` or a directory containing all four component folders.

### 6.4 Apps Bundle path (optional)

Path to an Apps Bundle `.tar.gz`. Leave empty to skip; you can install later with `AppsBundle_installer.sh` (see [Section 8](#8-apps-bundle-after-core-install)).

### 6.5 Mayastor (when enabled)

Asked as part of the questions, before anything is installed:

- **Target node** — Chosen from cluster nodes (auto-selected if only one node; falls back to a free-text prompt if the node list cannot be read).
- **Host tuning** — Allow the installer to apply labels, hugepages, and kubelet restarts if needed (recommended in greenfield setups).
- **Hugepages** — Total MiB (must be a positive even integer, minimum 2).
- **Disk** — AIO URI (e.g. `aio:///dev/disk/by-id/...`) or blank for guided discovery.

### 6.6 WeaverAI backend storage

This is the one question asked **during** installation rather than up front: the suggested
size is derived from the live Mayastor pool's free capacity, which does not exist until
Mayastor has been installed. You are prompted for **backend PVC size** (e.g. `10Gi`; a bare
integer is read as GiB). Because it is mid-install, `b` (back) does not apply here.

### 6.7 Confirmation

Unless `--validate-only` is set, the summary is followed by a choice: **`y`** to start,
**`w`** to go back to the questions, or **`a`** to abort. Nothing has been installed and no
images have been pushed at this point — everything up to here is read-only.

---

## 7. Namespace and health checks

- Default Kubernetes namespace for the platform: **`platform`**.
- After install, the script waits for:
  - Mayastor **io-engine** DaemonSet and at least one **online** DiskPool (when Mayastor was installed).
  - PVC **`weaverai-platform-backend-data`** bound.
  - Deployments **`weaverai-platform-backend`** and **`weaverai-platform-frontend`** rolled out.

DNS or `/etc/hosts` for your platform and API hostnames should point at the load balancer or ingress entry created by your environment.

---

## 8. Apps Bundle (after core install)

If you did not attach an Apps Bundle during core install, use the standalone installer (must be present next to `install.sh` in packaged builds, or under `Installation/dist/`):

```bash
bash Installation/dist/AppsBundle_installer.sh /path/to/AppsBundle.tar.gz
```

Optional flags:

```bash
bash Installation/dist/AppsBundle_installer.sh /path/to/AppsBundle.tar.gz \
  --namespace platform \
  --selector app.kubernetes.io/component=backend
```

The script finds the backend pod, copies catalog files into `/app/data/weaverai-catalog`, pushes images from bundle `image.tar` files, and can rewrite registry prefixes in YAML. Details: the header comments of `Installation/dist/AppsBundle_installer.sh`.

### 8.1 Open WebUI (chat)

Catalog path: `chat/open-webui`. Current bundle targets **app 0.9.5** / Helm chart **14.6.0**. See `Installation/apps/chat/open-webui/README.md`.

1. When the chart pin changes, refresh the chart with `./Installation/apps/chat/open-webui/fetch-charts.sh`; refresh the bundled `image.tar` with `Installation/prepare-apps-images.sh` (or rebuild the Apps Bundle with `Installation/create-apps-bundle.sh`).
2. Install from the WeaverAI UI (Categories → Chat → Open WebUI). `HTTPROUTE_HOSTNAME` is often auto-generated from your installed Gateway and domain suffix; override if needed.
3. **Optional OIDC SSO:** leave OIDC fields empty for normal built-in login. To enable OIDC, fill **all three** required fields in the install dialog:
   - `OAUTH_CLIENT_SECRET`, `KEYCLOAK_AUTH_HOSTNAME`, `KEYCLOAK_REALM` (optional: `OAUTH_CLIENT_ID`, default `open-webui`).
   - Discovery URL and redirect URI are composed in `values.yaml` from hostname, realm, and `HTTPROUTE_HOSTNAME`.
   - Create a **separate** Keycloak client (not the WeaverAI `platform` client). Redirect URI: `{GATEWAY_SCHEME}://{HTTPROUTE_HOSTNAME}/oauth/oidc/callback`.
   - Partial OIDC configuration is rejected; empty configuration omits OAuth env vars entirely.
   - `GATEWAY_LB_IP` remains optional (auto-filled from Gateway when empty).
4. Use **upgrade** reinstall to keep existing data; the installer reuses bound PVCs and annotates them so Helm does not delete data volumes.

First boot can take several minutes while embedding models download; probes allow extended startup.

---

## 9. GPU Operator (NVIDIA)

The **Apps Bundle** includes `gpu-operator/` with all NVIDIA GPU Operator images pre-pulled (~10 GB). After the core install and Apps Bundle apply, install the GPU Operator from the WeaverAI UI (Settings → GPU Operator) or via the API.

The GPU operator images are pre-configured to use `weaverai-registry.local` and are automatically pushed to your registry when you apply the Apps Bundle.

Supported components: driver, container-toolkit, device-plugin, dcgm, dcgm-exporter, mig-manager, node-feature-discovery, and more (v25.10.1).

---

## 10. Building bundles (operators / release engineering)

These scripts produce the installer archives described above. Run them on a packaging machine with internet access.

| Script | Output |
|--------|--------|
| `Installation/create-apps-bundle.sh` | Apps Bundle `AppsBundle-<timestamp>.tar.gz` + manifest from `Installation/apps/**`, optionally scoped to selected component paths. |
| `Installation/prepare-apps-images.sh` | Mirrors the images of every app catalog component into per-component `image.tar` (resolving registry rewrites from `values.yaml` vs. chart defaults); logs unresolvable refs to `image-gaps.txt`. Used before `create-zot-bundle.sh --with-apps`. |
| `Installation/create-core-bundle.sh` | Core Apps Bundle `.tar.gz` under `Installation/dist/` (optional `--no-images` for chart-only testing). |
| `Installation/create-zot-bundle.sh` | `ZotBundle.tar.gz` — Zot binary + images as OCI layouts + `manifest.txt`. Requires `skopeo`. Run **after** `create-core-bundle.sh` (core images) and, with `--with-apps`, after `prepare-apps-images.sh` (app images). |
| `Installation/create-installation.sh` | Self-extracting `Installation/dist/Installation` binary (embeds `install.sh`, `core/registry/`, `AppsBundle_installer.sh`). |

The Zot binary itself is gitignored. Fetch `zot-linux-<arch>` from
<https://github.com/project-zot/zot/releases> into `Installation/core/registry/` before
building a ZotBundle.

### 10.1 Registry host (`WEAVERAI_REGISTRY_HOST`)

`weaverai-registry.local` is the default registry host for Zot and private-registry installs. It plays two roles:

- **Placeholder token in catalog files.** Catalog `values.yaml` / `pipeline.yaml` files and bundle YAMLs reference images as `weaverai-registry.local/<repo>:<tag>`. Leave these literals as they are: the installers (`core/install.sh`, `dist/AppsBundle_installer.sh`, `keycloak-bundle/install.sh`) rewrite the token to the registry host you choose at install time (`REGISTRY_HOST`), and `prepare-apps-images.sh` matches on it when it reads catalog image refs.
- **Default host in the shell scripts.** The installer and bundle scripts read the host from one variable defined near the top of each script: `REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"` (`REGISTRY` in `prepare-apps-images.sh`).

To use a different registry host name, export `WEAVERAI_REGISTRY_HOST` before running the scripts:

```bash
export WEAVERAI_REGISTRY_HOST=registry.example.com
```

When it is unset, every script behaves exactly as before (`weaverai-registry.local`). An explicit `REGISTRY_HOST` (installers, `install-zot.sh`) still takes precedence. In `core/install.sh` the variable only changes the default offered by the Zot registry-host prompt. Set it to the same value when you build bundles (`create-core-bundle.sh`, `create-zot-bundle.sh`, `prepare-apps-images.sh`) and when you install them, because the build scripts tag the mirrored images with that host.

---

## 11. Troubleshooting

**Start with the install log.** Its path is printed at the start of every run and in the final
report (see [Section 4.1](#41-install-log)); read it with `less -R`. When a step fails you can
also press `l` for that step's output or `v` for the whole log without leaving the installer.

| Symptom | What to check |
|---------|----------------|
| `kubectl cannot reach a cluster` | `KUBECONFIG`, network, cluster API reachability. The installer offers to retry, so you can fix it in another terminal and continue. |
| `Missing required command` | Install `kubectl`, `helm`, `tar`, `curl`, `awk`, `sed`, `python3`, `paste`. `docker` is required only when images have to be pushed — not for InternetAccess mode, and not for Zot mode with a `--zot-bundle`. |
| `Image parity check failed` | Rebuild the Core bundle so each component’s `image.tar` matches the images declared in the chart + `values.yaml`. |
| Gateway hostname errors | The platform, API and Keycloak hostnames must all match the gateway wildcard. The installer sends you back to the offending hostname rather than exiting. |
| TLS file errors | Certificate and key must be PEM; key must look like a private key block. These are checked at the prompt. |
| Zot not reachable | DNS/`/etc/hosts` for the registry host, firewall, TLS; re-run with sufficient privileges. |
| `N of M seeded images are not served` | The ZotBundle does not match the charts. Rebuild it from the same Core bundle (`create-zot-bundle.sh`). |
| Registry reachable but "not trusted" | The registry's CA is not in this host's trust store. The installer re-applies the CA rather than reinstalling Zot — reinstalling would mint a new CA and break every other client. |
| `ImagePullBackOff` after skipping a step | You skipped a push/registry/staging step. Re-run the installer; skipping is reported as **DEGRADED** in the final report. |
| PVC stuck pending | Storage class, Mayastor pool online, or cluster default storage. |
| Apps installer missing | Run from a full `create-installation.sh` payload or copy `AppsBundle_installer.sh` beside `install.sh` as the error message suggests. |
| Prompts invisible / `end of input on the terminal` | The installer is interactive and reads from `/dev/tty`. Run it from a real terminal (`tmux` is fine); for unattended re-runs use `--use-answers` with a complete answer file. |

---

## 12. Quick reference — install order inside the cluster

```
metalb (optional) → gateway (optional) → keycloak (optional)
   → mayastore | lvmlocalpv (optional) → weaverai (required)
```

WeaverAI is always the final core component; Apps Bundle deployment runs only after backend and frontend are healthy.

Full step list as the installer reports it:

```
resolve-bundle  validate-bundle  preflight  init-workspace
zot-seed  registry-trust  registry-login
stage-components
push-metalb  push-gateway  push-keycloak  push-mayastore  push-lvmlocalpv  push-weaverai
install-metalb  install-gateway  install-keycloak  install-mayastore  install-lvmlocalpv
backend-pvc-size  install-weaverai  health-check  apps-bundle
```

Steps that do not apply to your configuration are marked `n/a` and never run — for example
every `push-*` step when a ZotBundle supplied the images, or `registry-login` in Zot mode.

---

*Installer source: `Installation/core/install.sh`. Behavior described here reflects that script; if the script changes, verify prompts and flags against `./install.sh --help` and the script header comments.*
