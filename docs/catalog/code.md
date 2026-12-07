# Code (`Installation/apps/code/`)

Manage coding and development workspace components (`category.yaml`).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `gitea` | Self-hosted all-in-one Git service: hosting, code review, team collaboration, package registry, CI/CD. Optional Keycloak SSO (`KEYCLOAK_AUTH_HOSTNAME`, `GATEWAY_LB_IP`); local registration disabled when SSO is wired. | yes | `RELEASE_NAME`, `NAMESPACE`, `HTTPROUTE_HOSTNAME`, optional `KEYCLOAK_*` | [pipeline.yaml](../../Installation/apps/code/gitea/pipeline.yaml) |
| `code-server` | VS Code running on a remote server, accessible through the browser. | yes | `GITEA_NAMESPACE`, `GITEA_SERVICE`, `GITEA_ADMIN_USER`/`GITEA_ADMIN_PASSWORD`, `GITEA_BOT_USER`, `GITEA_TOKEN_NAME`, `GITEA_EXTERNAL_URL` | [pipeline.yaml](../../Installation/apps/code/code-server/pipeline.yaml) |
| `opencode` | AI coding agent with a web UI (publish/install the `opencode` terminal app on a server, access it from the browser). | yes | `HTTPROUTE_HOSTNAME`, `OPENCODE_SERVER_PASSWORD` (required), optional `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` | [pipeline.yaml](../../Installation/apps/code/opencode/pipeline.yaml) |

## Notes

- **`code-server` requires `gitea` to already be installed.** Its
  `pipeline.yaml` description says it "auto-provisions a Gitea API token and
  writes it into the user's `~/.git-credentials`", and its install script
  probes `$GITEA_SERVICE.$GITEA_NAMESPACE.svc.cluster.local` and fails with
  `"Is gitea installed in namespace $GITEA_NAMESPACE? (it must be installed
  before code-server)"` if Gitea isn't reachable within 90s. Install order:
  `gitea` first, then `code-server`.
- **`opencode` uses a dedicated chart, not `generic-app-chart`.** The generic
  chart forces `runAsNonRoot`, but the upstream image
  (`ghcr.io/anomalyco/opencode`) runs as root, so the component carries its
  own `chart-*.tgz` (root container, fixed 4096 port, `extraEnvVars` pass-through).
  The web server binds `0.0.0.0` via `--hostname` and requires
  `OPENCODE_SERVER_PASSWORD` to listen on a non-loopback interface.
- **`opencode` ships in the ZotBundle.** `Installation/prepare-apps-images.sh`
  mirrors its image into `image.tar`, which `create-zot-bundle.sh --with-apps`
  sweeps.

## See also

- [overview.md](overview.md) for the pipeline/category schema and install flow.
