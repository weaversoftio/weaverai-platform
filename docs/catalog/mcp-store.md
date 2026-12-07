# MCP Store (`Installation/apps/mcp/`)

Model Context Protocol servers published and installed via the platform
(`category.yaml` title "MCP Store", `order: 9`). Named `mcp-store.md` here
to avoid confusion with the unrelated `mcp/` dev-tooling directory elsewhere
in this repo (the MCP client server at repo root) and with `apps/sdlc/dev-mcp/`.

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `example-echo` | Demo MCP entry that points at a public echo MCP server, used for smoke tests. | no | `app_name: example-echo`, `version: 0.1.0` | [pipeline.yaml](../../Installation/apps/mcp/example-echo/pipeline.yaml) |
| `app-pilot` | Lifecycle-only custom-apps MCP (source under `apps/sdlc/apppilot/`). Pod uses an `apppilot`-role `wpat_` against **internal** `/api/apppilot/*` (`APPPILOT_FLAG`). Alongside `dev-mcp`, not a replacement. | no | Secret `apppilot-secrets`, `MCP_HTTP_PORT=8080` | [apppilot.md](apppilot.md), [README](../../Installation/apps/mcp/apppilot/README.md) |
| `openshell-mcp` | Independent MCP that controls the NVIDIA OpenShell gateway (workspaces, members, sandboxes, exec, logs, policies). Sibling `openshell-mcp` image; gRPC with TLS + mTLS + Keycloak client credentials; what it may do is decided by the gateway (realm role + workspace membership). Uses its own gateway, the `apps/sdlc/openshell-mcp-sandboxes` component (own sandbox area, 4 CPU / 8Gi per sandbox, public-internet fence, token audience `openshell-mcp`), never NYXUS's. | no | Secret `openshell-mcp-secrets`, `OPENSHELL_WORKSPACE=mcp`, optional `OPENSHELL_MCP_READ_ONLY` | [README](../../Installation/apps/mcp/openshell-mcp/README.md) |

## Notes

- Admins can publish from the MCP Store UI via **Publish MCP → Import JSON**,
  uploading the same publish-manifest JSON used with
  `curl -d @publish-manifest.example.json` against `POST /api/mcp/publish`
  (or `/api/mcp/publish-external` for `kind: external` / top-level
  `upstream_url`). See
  [`openshell-mcp/publish-manifest.example.json`](../../Installation/apps/mcp/openshell-mcp/publish-manifest.example.json).
  Publish does not create Secrets/ConfigMaps — apply those separately before
  install. Optional **Also install after publish** mirrors registry import's
  auto-install.
- MCP Store entries are written/validated by
  `backend/app/services/mcp_catalog.py` (manifest validation, semver, and the
  `pipeline.yaml` writer for new entries), and their catalog root is
  `get_mcp_catalog_root()` (`<catalog>/mcp`), distinct from the generic
  `get_catalog_root()` used for other categories.
- Image-kind ("http"/"stdio"/"custom-built") MCP Store entries deploy via the
  shared `mcp-server` Helm chart in `apps/_shared/mcp-server-chart/` (see
  [shared-templates.md](shared-templates.md)), not a per-component chart —
  `example-echo` is config-only; `app-pilot` and `openshell-mcp` are image-kind
  entries.
- `mcp_catalog.py` recognizes kinds `http`, `stdio`, `custom-built`,
  `external` and transports `http`, `sse`.
- Do **not** place integration MCP servers under repo-root `mcp/` — that tree
  is the `waip-mcp` Python client package. Catalog path is
  `Installation/apps/mcp/<integration-name>/`.

## See also

- [shared-templates.md](shared-templates.md) — the shared `mcp-server` chart used to deploy MCP Store entries.
- [overview.md](overview.md) for the pipeline/category schema and install flow.
