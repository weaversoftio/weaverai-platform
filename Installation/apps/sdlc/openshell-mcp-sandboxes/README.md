# OpenShell for MCP (catalog component)

A separate NVIDIA OpenShell 0.1.2 gateway, used only by the OpenShell MCP (MCP Store entry `openshell-mcp`). It is not NYXUS's gateway.

| | NYXUS gateway (`openshell` component) | This gateway |
|---|---|---|
| Release / namespace | `openshell` / `openshell` | `mcp-openshell` / `mcp-openshell` |
| Sandboxes | `nyxus-sandbox`, owned by NYXUS | `mcp-sandbox`, owned by this component |
| Size per sandbox | 0.5 CPU / 4Gi (NYXUS chart) | **4 CPU / 8Gi**; the area holds about 2 at once (10 CPU / 20Gi in total) |
| Token audience | `openshell` | **`openshell-mcp`** (tokens for one gateway are refused by the other) |
| Outer network fence | gateway, DNS, workload only | the same, **plus the public internet on 80/443**; never private or cluster addresses, and never the platform's own public address |

The fence is only the outer limit. Each sandbox's OpenShell policy (`sandbox_create`'s `policy`) still decides which public sites it may reach, and which program may reach them. With no policy, a sandbox reaches nothing.

## What it installs

| Step | What |
|---|---|
| 1 | Namespace `mcp-openshell` (Pod Security baseline, as for the NYXUS gateway). |
| 2 | Namespace `mcp-sandbox` (restricted), its limits and quota, its deny-all and supervisor/workload NetworkPolicies (`sandbox-area.yaml`), and the Calico fence (`supervisor-fence.yaml`). |
| 3 | The gateway: the vendored chart `chart-0.1.2.tgz`, the same images and Keycloak realm as the NYXUS gateway, and its own audience (`openshell-mcp`) and TLS bundle. |
| 4 | A copy of its client TLS bundle into `mcp-sandbox` (the supervisors mount it there). |
| 5 | Gateway ingress: only its peers, its supervisors, and `mcps/openshell-mcp`. |

## Prerequisites

- The **OpenShell** component is installed (the Agent Sandbox CRD and controller, and the mirrored images).
- Calico with calico-apiserver (the `projectcalico.org/v3` API).
- Nodes with kernel 6.2 or newer and Landlock.

## Keep apart from the NYXUS gateway

- `RELEASE_NAME` must never be `openshell`. Reinstalling the OpenShell component removes any other release with that name.
- Both gateways trust the same realm, but not the same audience. NYXUS's tokens (audience `openshell`) are refused here. The `openshell-mcp` Keycloak client's tokens carry only `openshell-mcp`, so they are refused at NYXUS's gateways.

## After the first install (one time)

1. The MCP's workspace `mcp` on this gateway: give the `openshell-mcp` client `openshell-admin` for a moment, create the workspace, add the client as a member, then remove the role. See the MCP README, step 2.
2. The MCP's Secret `mcps/openshell-mcp-secrets` must hold THIS gateway's client TLS bundle (`mcp-openshell/openshell-client-tls`). Its publish manifest sets `OPENSHELL_ENDPOINT=mcp-openshell.mcp-openshell.svc:8080`.

## Uninstall

1. Delete the MCP's sandboxes first.
2. Uninstall this component. That removes the gateway release.
3. These stay on purpose; delete them by hand when the removal is final:
   - the namespaces `mcp-sandbox` and `mcp-openshell`, with the chart's kept Secrets and data volume;
   - the Calico rule `default.mcp-sandbox-supervisor-egress`.
