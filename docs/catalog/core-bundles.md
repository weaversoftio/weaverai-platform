# Core Bundles (`Installation/core/`)

`Installation/core/` holds cluster infrastructure bundles that are installed
once, outside the generic component-category pipeline flow described in
[overview.md](overview.md). Each bundle directory has its own standalone
`install.sh` (env-var driven, `VALIDATE_ONLY` supported on several) rather
than a `pipeline.yaml`. `Installation/core/install.sh` drives these during an
install — packaged as the self-extracting
`dist/Installation` binary via `create-installation.sh` (see
`docs/installer/`). There is no separate top-level `Installation/install.sh`
wrapper.

## Bundles

| Bundle | Purpose |
|---|---|
| `gateway/` | Installs NGINX Gateway Fabric (Gateway API CRDs + chart) that all HTTPRoutes attach to. Applies `ClientSettingsPolicy` (100 GiB body / **6h** body timeout for Model Gallery uploads; NGF 1.5.x does not support SnippetsFilter/`--snippets`), optional TLS, and `NginxProxy` (HTTP/2 disabled). |
| `keycloak/` | Installs Keycloak (chart `keycloak-25.2.0.tgz`) for platform SSO/OIDC; includes `bootstrap-realm.sh` and `configure-weaverai-oidc.sh` helpers. Optional — the platform works with built-in login when Keycloak isn't installed (see the OIDC notes in [chat.md](chat.md)). |
| `lvmlocalpv/` | Installs OpenEBS LVM LocalPV (chart `lvm-localpv-1.8.1.tgz`) and a `StorageClass`, providing local-volume dynamic provisioning. Defaults to the `kube-system` namespace. |
| `mayastore/` | Installs OpenEBS Mayastore (chart `chart-2.9.3.tgz`), a `DaemonSet`, `DiskPoolCrd`, and `StorageClass` — a replicated block-storage engine alternative to LVM LocalPV. |
| `metalb/` | Installs MetalLB (chart `chart-0.15.2.tgz`) plus an `IPAddressPool`, providing LoadBalancer IPs for on-prem/bare-metal clusters (used by the Gateway's external IP). |
| `registry/` | `install-zot.sh` — standalone installer for a host-level Zot OCI registry (systemd, not a Helm chart), used as the platform's internal image registry. The in-cluster `zot` UI proxy component (see [ui-monitoring.md](ui-monitoring.md)) fronts this registry through the Gateway. |
| `weaverai/` | Installs the WeaverAI Platform chart itself (`weaverai-platform-0.1.1.tgz` — the backend + frontend containers), with an `HTTPRoute.yaml` (API + `/api` request timeouts **21600s**) and options to also trigger Gateway/Keycloak install (`INSTALL_GATEWAY`, `INSTALL_KEYCLOAK`). Its default `values.yaml` lives in `backend/deploy/values.yaml` (tracked with the backend it configures, not here) — `create-core-bundle.sh` copies it in when packing the bundle. |

## Notes

- `core/generic-app-chart/` and `core/mcp-server-chart/` also exist as
  directories here (unpacked Helm chart sources: `Chart.yaml` + `templates/`),
  but per `backend/app/catalog_paths.py`'s own comments, the backend never
  reads these at runtime — it always resolves the packaged `.tgz` versions
  under `Installation/apps/_shared/{generic-app-chart,mcp-server-chart}/`
  instead, "since only the former is guaranteed present at runtime
  (`WEAVERAI_CATALOG_ROOT` / AppsBundle-delivered)". Treat `core/` copies as
  the chart-authoring source, not the deployed artifact — see
  [shared-templates.md](shared-templates.md).
- All bundles here use plain `install.sh` scripts (most support
  `VALIDATE_ONLY=true` for a dry run), not the `pipeline.yaml` install-step
  schema used by `Installation/apps/` components.

## See also

- [shared-templates.md](shared-templates.md) — the `_shared` packaged charts actually consumed at runtime.
- [overview.md](overview.md) — the generic component pipeline flow these core bundles predate/sit outside of.
