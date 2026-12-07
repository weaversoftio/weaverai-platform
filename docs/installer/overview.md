# Installer — Overview

Index of the installer docs and bundle tooling under `Installation/`. This page is a pointer — read the linked doc or script header for the real detail.

## Docs

| Doc | Purpose | When to use |
|---|---|---|
| [`Installation/INSTALLATION_USER_MANUAL.md`](../../Installation/INSTALLATION_USER_MANUAL.md) | How to install the WeaverAI core platform on a Kubernetes cluster via the interactive installer, optional kubeadm bootstrap of a bare VM, registry modes (Zot / your registry / internet access), and the Apps Bundle add-on. | Fresh install on a new cluster or VM — start here. |

## Bundle-creation scripts

| Script | Purpose | When to use |
|---|---|---|
| `Installation/install-k8s.sh` | Bootstraps a single-node kubeadm cluster (containerd + kubeadm + flannel) on Debian/Ubuntu. | Starting from a bare VM with no Kubernetes. |
| `Installation/create-core-bundle.sh` | Packs `Installation/core/**` (metalb, gateway, keycloak, mayastore, lvmlocalpv, weaverai) into `CoreBundle.tar.gz`, optionally with images. | Building the mandatory Core Apps Bundle for a fresh install. |
| `Installation/create-apps-bundle.sh` | Packs `Installation/apps/**` into `AppsBundle-<timestamp>.tar.gz` + manifest, optionally scoped to selected component paths. | Building the optional Apps Bundle (catalog apps) for an already-running or fresh install. |
| `Installation/prepare-apps-images.sh` | Mirrors upstream images for every app catalog component into per-component `image.tar`, resolving registry rewrites from `values.yaml` vs. chart defaults; logs unresolvable refs to `image-gaps.txt`. | Populating app images before `create-zot-bundle.sh --with-apps`. |
| `Installation/create-zot-bundle.sh` | Builds `ZotBundle.tar.gz` — the Zot binary plus images as OCI layouts (core images, and with `--with-apps` every app image) and optionally the app configs. Requires `skopeo`. | Pre-seeding a Zot registry so the target needs no `docker` and pushes nothing. |
| `Installation/create-installation.sh` | Builds the self-extracting `dist/Installation` script that embeds `core/install.sh` + `core/registry` + the Apps Bundle installer. | Producing a single-file installer artifact to copy to the target machine. |
| `Installation/create-keycloak-bundle.sh` | Packs `Installation/core/keycloak` into `KeycloakBundle-<timestamp>.tar.gz` for retrofitting SSO onto an already-installed platform. | Adding Keycloak SSO after the fact, without a full core reinstall. |
| `Installation/merge-docker-archives.py` | Merges multiple `docker save` tar archives into one. | Combining per-component `image.tar` files. |

## Protect-platform (deny-delete)

| Path | Purpose |
|---|---|
| `Installation/core/protect-platform/` | RBAC + ValidatingAdmissionPolicy so users and automated agents cannot delete core platform resources, core Helm releases, or labeled PVCs. Applied by default at the end of `core/weaverai/install.sh` (`PROTECT_PLATFORM=true`). See [that dir's README](../../Installation/core/protect-platform/README.md). |

## See also

- [`Installation/INSTALLATION_USER_MANUAL.md`](../../Installation/INSTALLATION_USER_MANUAL.md)
- [`Installation/core/protect-platform/README.md`](../../Installation/core/protect-platform/README.md)
