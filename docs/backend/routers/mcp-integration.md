# MCP Store

> **Disambiguation — read this first.** This page documents the backend's
> **MCP Store** feature: `api/mcp.py` (publish/list/install/uninstall MCP
> server entries as catalog components) and `api/mcp_proxy.py` (proxy calls to
> an installed MCP server through the platform with auth + audit). It has
> **nothing to do** with `mcp/` at the repo root — that's **waip-mcp**, a
> separate stdio MCP server that wraps *this backend's own REST API* for use
> by an agent (see `mcp/README.md` and `docs/mcp/*`). The two are easily confused because both
> involve "MCP" and both involve HTTP proxying, but one is a feature *of* the
> platform (letting admins register and expose third-party MCP servers to
> agents) and the other is a *client* of the platform (letting an agent drive
> the platform itself). Nothing below relates to `mcp/src/waip_mcp/`.

The MCP Store lets an admin publish an MCP server manifest (container image +
transport for `http`/`stdio` kinds, or an upstream URL for `external` kind),
install it into the cluster (or point at the external URL), introspect its
tools, and expose it to callers through `/api/mcp-proxy/{name}/...` with
per-entry RBAC and audit logging. It also integrates with the public
[MCP registry](https://registry.modelcontextprotocol.io)-style server to
search/import third-party server listings.

**Mounted at:** `/api/mcp`, `/api/mcp-proxy`

## Code map

- Backend: `backend/app/api/mcp.py`, `backend/app/api/mcp_proxy.py`, `backend/app/services/mcp_catalog.py`, `backend/app/services/mcp_introspect.py`, `backend/app/services/mcp_registry_client.py`, `backend/app/services/ssrf_guard.py`
- Frontend: `frontend/src/pages/Categories/Mcp/McpEntryDetail.tsx` (list/publish UI in `McpCatalogList.tsx`/`PublishMcpModal.tsx` in the same dir) — Connection tab builds a proxy URL + per-client (Claude/Cursor/opencode/Codex) setup command from a freshly minted service token.
- MCP tool: `mcp/src/waip_mcp/tools/mcp_store.py` — a **waip-mcp** wrapper that calls *these* `/api/mcp*` endpoints; still not to be confused with the MCP Store feature itself.

## Key endpoints — `/api/mcp`

| Method & path | Purpose |
|---|---|
| `POST /api/mcp/publish` | Publish a new `http`/`stdio` kind entry (validated manifest, unique name+version) |
| `POST /api/mcp/publish-external` | Publish a `kind=external` entry pointing at an upstream URL (+ optional secret-ref auth header) |
| `GET /api/mcp` | List entries (latest version per name, install status) |
| `GET /api/mcp/installed` | List installed entries with proxy URL, tools, upgrade-available flag |
| `GET /api/mcp/registry/search` | Search the public MCP registry |
| `GET /api/mcp/registry/servers/{server_name}` | Get one registry server's detail |
| `POST /api/mcp/registry/import` | Import a registry server as a new entry (optionally auto-install) |
| `GET /api/mcp/{name}/logo` \| `/audit` \| `/versions` | Logo asset, audit log, version history |
| `DELETE /api/mcp/{name}/{version}` | Delete one published version (blocked if currently installed) |
| `GET /api/mcp/{name}` | Entry detail (latest version, manifest, install status, tools) |
| `POST /api/mcp/{name}/install` | Install the latest published version |
| `GET /api/mcp/{name}/tools` \| `POST .../refresh-tools` | List / re-introspect the MCP server's tools |
| `POST /api/mcp/{name}/uninstall` | Uninstall |

## Key endpoints — `/api/mcp-proxy`

| Method & path | Purpose |
|---|---|
| `{GET,POST,PUT,DELETE} /api/mcp-proxy/{name}/{path}` | Forward the request to the installed MCP server's service URL (or, for `external` kind, its upstream URL), enforcing per-entry RBAC and writing an audit log row; transparently handles SSE (`text/event-stream`) responses by streaming rather than buffering |

## Notes

- **Image-kind installs reuse the catalog pipeline engine**: `mcp_catalog.dispatch_install()`
  synthesizes an in-memory `pipeline.yaml`-equivalent structure and runs it
  through `pipeline_execution_service.execute_pipeline_yaml()` — the exact
  same engine documented in
  [catalog-and-installations.md](catalog-and-installations.md) — deploying
  into a dedicated `mcps` namespace (`mcp_catalog.MCP_NAMESPACE`). `external`
  kind entries skip cluster deploy entirely; install is just recording the
  upstream URL.
- **RBAC is per-entry, not per-route**: `mcp_proxy.py`'s `_check_rbac()`
  allows the request only if the caller's role is `admin`, the manifest marks
  `public: true`, or the caller's role is in the manifest's `allowed_roles`
  list — this is independent of (and layered on top of) the global
  `authz_middleware`'s viewer/admin split.
- **SSRF guard on external entries**: every proxied request to an `external`
  kind entry re-validates the upstream URL via
  `ssrf_guard.assert_public_http_url()` **at request time**, not just at
  publish time — guards against DNS rebinding or an upstream host that's
  since resolved to an internal address.
- **Audit logging** (`McpAuditLog` rows: caller, tool name extracted from a
  `tools/call` JSON-RPC body, status code, latency) is on by default per
  entry and can be disabled via the manifest's `audit: false`.
- `_introspect_sync()` deliberately runs on a **real** `threading.Thread`
  (captured at import time as `_RealThread`) rather than whatever thread the
  route handler is on, specifically so it survives test suites that
  monkeypatch `threading.Thread` to run installs synchronously — worth
  knowing if this code looks over-engineered at a glance.
- The dev-mcp bootstrap in `main.py` (`run_dev_mcp_bootstrap_once`, gated by
  `ENABLE_DEV_MCP_AUTO_INSTALL`) publishes and installs the built-in dev-mcp
  server through this exact same `_do_publish`/`_start_install` machinery —
  see [dev-apps.md](dev-apps.md) for what dev-mcp itself is.

## Services

- `mcp_catalog.py` — manifest validation, catalog file write/delete, install/uninstall dispatch (reusing `pipeline_execution_service`), semver helpers.
- `mcp_introspect.py` — connects to an installed/external server and caches its tool list.
- `mcp_registry_client.py` — client for the public MCP registry (search/get/derive-install-options).
- `ssrf_guard.py` — `assert_public_http_url()`, shared by the proxy and (implicitly) publish-external validation.

## Auth / RBAC

Neither `mcp.py` nor `mcp_proxy.py` declares route-level
`require_viewer`/`require_admin` dependencies; both prefixes
(`/api/mcp`, `/api/mcp-proxy`) are in the middleware's
`viewer_allowed_prefixes`, so a viewer can read/call GET routes but is
blocked from all POST/DELETE (publish/install/uninstall) by the middleware's
method check. The proxy's own per-entry `allowed_roles`/`public` check (above)
applies on top of that for the actual MCP calls.
