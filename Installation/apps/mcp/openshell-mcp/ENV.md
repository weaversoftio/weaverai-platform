# OpenShell MCP: environment variables

Secrets come from the Secret `openshell-mcp-secrets` (see `secret.example.yaml`). Everything else is plain env in the publish manifest. A missing or bad value stops the pod at startup, with the reason in its log.

## Required

| Variable | Secret? | Description |
|---|---|---|
| `OPENSHELL_CA_CERT` | **Yes** | PEM. `ca.crt` of `mcp-openshell/openshell-client-tls` (OpenShell for MCP). |
| `OPENSHELL_CLIENT_CERT` | **Yes** | PEM. `tls.crt` of the same Secret (the mTLS client certificate). |
| `OPENSHELL_CLIENT_KEY` | **Yes** | PEM. `tls.key` of the same Secret. |
| `OPENSHELL_OIDC_CLIENT_SECRET` | **Yes** | The secret of the Keycloak client `openshell-mcp`. |
| `OPENSHELL_OIDC_ISSUER` | Plain | The realm's public URL, the same value as OpenShell for MCP's `KEYCLOAK_ISSUER_URL`. Must be `https`. |
| `OPENSHELL_OIDC_CLIENT_ID` | Plain | `openshell-mcp`. |

## Optional

| Variable | Default | Description |
|---|---|---|
| `OPENSHELL_ENDPOINT` | `openshell.openshell.svc:8080` | Gateway gRPC `host:port`. With this packaging: `mcp-openshell.mcp-openshell.svc:8080` (set in the manifest). |
| `OPENSHELL_WORKSPACE` | (none) | Workspace used when a tool call names none. With no default, every call must pass `workspace`. |
| `OPENSHELL_MCP_READ_ONLY` | `false` | `true` = the changing tools (create, delete, start, stop, exec, members) are not offered at all. |
| `OPENSHELL_OIDC_AUDIENCE` | `openshell` | Must match the gateway's `server.oidc.audience`. With this packaging: `openshell-mcp` (set in the manifest). |
| `OPENSHELL_OIDC_SCOPES` | (none) | Space-separated extra scopes. |
| `OPENSHELL_TLS_SERVER_NAME` | (endpoint host) | Override the name checked on the gateway's certificate. |
| `OPENSHELL_RPC_TIMEOUT_S` | `30` | Per-call deadline. |
| `OPENSHELL_EXEC_TIMEOUT_MAX_S` | `600` | Highest `timeout_s` that `sandbox_exec` accepts. |
| `OPENSHELL_RESERVE_CPU` | `500m` | The most CPU a sandbox reserves on its node. Its `cpu` limit may be higher; it uses the rest when the node is free. |
| `OPENSHELL_RESERVE_MEMORY` | `1Gi` | The same for memory. A sandbox above its reservation can be stopped first when the node runs out of memory. |
| `OPENSHELL_OUTPUT_MAX_BYTES` | `65536` | Output kept per stream from `sandbox_exec`. Beyond it, the head and the tail are kept. |
| `MCP_HTTP_PORT` | `8080` | Listen port (`/mcp`). |
| `OPENSHELL_INSECURE_LOCAL` | `false` | Dev only: plaintext, no auth. Refused unless the endpoint is loopback. |

## Auth model

- **Inbound (to the MCP):** none on the pod. Clients go through the platform mcp-proxy with an admin `wpat_` connection token.
- **Outbound (to the gateway):** TLS + mTLS client certificate, plus a Keycloak client-credentials bearer token on every call.
- **What it may do** is decided by the gateway: the client's realm role and its workspace memberships (README step 2).
