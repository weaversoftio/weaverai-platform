# SDLC (`Installation/apps/sdlc/`)

`apps/sdlc/category.yaml` titles the category "SDLC" (order 4). It is not in
`CATALOG_NON_CATEGORY_TOP_LEVEL`, so it is listed as a normal component
category.

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `openshell` | NVIDIA OpenShell 0.1.2 sandbox gateway plus the Agent Sandbox v1.0.4 CRD/controller: the sandbox runtime of NYXUS (TLS + mTLS + Keycloak OIDC, telemetry off, vendored chart, images by digest). Install it **before** `nyxus`. | no | `KEYCLOAK_ISSUER_URL`, `SANDBOX_NAMESPACE`, `STORAGE_CLASS` | [README.md](../../Installation/apps/sdlc/openshell/README.md) |
| `nyxus` | NYXUS SDLC controller (autonomous ticket-to-deploy factory); every agent command runs in an OpenShell sandbox. Its chart's pre-install/pre-upgrade bootstrap Job creates the Keycloak client, the TLS/OIDC Secrets and the OpenShell workspace. | no | `KEYCLOAK_ISSUER_URL`, `SANDBOX_NAMESPACE`, gateway key, Gitea bot token | [README.md](../../Installation/apps/sdlc/nyxus/README.md) |
| `dev-mcp` | Remote MCP tool server for scaffolding, iterating on, and shipping agent-built apps on the platform, plus S3/Garage object storage, Gitea PR/issue review, CI build-log inspection, and internal-registry browsing — one MCP connection for the whole build→ship→operate loop. | n/a (MCP tool server, not a web app) | — | [README.md](../../Installation/apps/sdlc/dev-mcp/README.md) |
| `apppilot` | Lifecycle-only MCP for custom apps (create/update/build/deploy/delete). Uses a scoped `apppilot` service-token role against `/api/apppilot/*`. Packaged under MCP Store as `app-pilot`; keeps `dev-mcp` for power users. | n/a (MCP tool server) | — | [README.md](../../Installation/apps/sdlc/apppilot/README.md), [catalog/apppilot.md](apppilot.md), [mcp packaging](../../Installation/apps/mcp/apppilot/README.md) |

## Notes

- Unlike the other components in this repo, `dev-mcp` is source code (a
  Python MCP server under `src/`, with `tests/` and a `build.sh`) rather than
  a `pipeline.yaml` + Helm chart directory — at the time of writing this
  directory has no `pipeline.yaml` of its own, only a `README.md`, `build.sh`,
  `src/`, and `tests/`.
- `dev-mcp` has no CI pipeline of its own; a new version is built with its
  `build.sh` (default tag `weaverai-registry.local/weaverai/dev-mcp:0.2.0`),
  pushed to the platform registry, and rolled out through the MCP Store — see
  its README. Because it has no chart/pipeline, `prepare-apps-images.sh` does
  not mirror it; it reports it as a "no images" gap when no `image.tar` exists.
- **Auto-bootstrap:** the core `weaverai` component install sets
  `ENABLE_DEV_MCP_AUTO_INSTALL=true` + `DEV_MCP_IMAGE` on the platform backend
  deployment (opt-in: both must be set). The backend then publishes the
  built-in dev-mcp MCP Store entry and installs it from the bundled registry
  image. `DEV_MCP_GITEA_ADMIN_USER`/`DEV_MCP_GITEA_ADMIN_PASSWORD` default to
  the gitea catalog defaults (`gitea_admin` / the `GITEA_ADMIN_PASSWORD` you set at install) — change them if
  the deployed Gitea admin differs, or dev-mcp installs but can't mint Gitea
  PATs.

## See also

- [Installation/apps/sdlc/dev-mcp/README.md](../../Installation/apps/sdlc/dev-mcp/README.md) — running tests, rolling out a new version.
- [overview.md](overview.md) for the pipeline/category schema and install flow.
