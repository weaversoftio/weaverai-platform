# OpenShell MCP (WeaverAI MCP Store)

An independent MCP server that controls the cluster's **NVIDIA OpenShell** gateway: workspaces, members, sandboxes, running commands in sandboxes, sandbox logs and policies (17 tools, the list is in the source repo's README). It is not part of NYXUS. It uses its OWN OpenShell gateway, the catalog component **OpenShell for MCP** (`apps/sdlc/openshell-mcp-sandboxes`): its own sandbox area (up to 4 CPU / 8Gi per sandbox), its own outer fence that allows the public internet, and its own token audience. It never uses NYXUS's gateways.

| Piece | Location |
|---|---|
| MCP server source / image | Separate `openshell-mcp` repository (not part of this repository). |
| This packaging | `Installation/apps/mcp/openshell-mcp/` |
| The gateway | Catalog component `Installation/apps/sdlc/openshell-mcp-sandboxes/` (needs `apps/sdlc/openshell` for the shared Agent Sandbox controller) |

```
Open WebUI / any MCP client
   |  Bearer admin wpat_ (connection token)
   v
WeaverAI /api/mcp-proxy/openshell-mcp/mcp
   v
Service openshell-mcp.mcps.svc:8080 -> /mcp
   |  gRPC: TLS + mTLS client cert + Keycloak client-credentials token
   v
mcp-openshell.mcp-openshell.svc:8080 (OpenShell for MCP) -> sandboxes in mcp-sandbox
```

**What it may do is decided by the gateway**, from the Keycloak client's realm role and its workspace memberships. With the default role (`openshell-user`) it sees only the workspaces it is a member of. Its tokens carry only the audience `openshell-mcp`, so NYXUS's gateways refuse them, and this gateway refuses NYXUS's tokens.

Changing tools (create, delete, start, stop, exec, member changes) are marked so MCP clients ask a person first. Set `OPENSHELL_MCP_READ_ONLY=true` to offer only the read tools.

## Prerequisites

1. The catalog components **OpenShell** (`apps/sdlc/openshell`, for the shared Agent Sandbox controller) and **OpenShell for MCP** (`apps/sdlc/openshell-mcp-sandboxes`) are installed. The second one's gateway admits `mcps/openshell-mcp` on 8080.
2. The image is built and pushed: in the `openshell-mcp` repo, `IMAGE=weaverai-registry.local/weaverai/openshell-mcp:0.1.3 ./build.sh`.
3. Pods can reach the Keycloak issuer URL (`KEYCLOAK_ISSUER_URL` of OpenShell for MCP) over https.

## Install

### 1. Keycloak client (realm `weaverai`)

In the Keycloak admin console, create the client `openshell-mcp`:
- Client authentication **on**, **Service accounts** on, every login flow off.
- Add a mapper of type **Audience**, with included custom audience **`openshell-mcp`** (not `openshell`: that is NYXUS's gateways') and "Add to access token" on.
- Under Service account roles, assign the realm role **`openshell-user`**. Assign `openshell-admin` instead only if this MCP should manage every workspace.
- Copy the client secret (Credentials tab).

### 2. Its workspace

Give the client a workspace of its own on OpenShell for MCP, named `mcp` (the manifest's `OPENSHELL_WORKSPACE`). One way, using the MCP itself:
1. Temporarily also assign `openshell-admin` to the service account.
2. After step 5, call `gateway_status`. Note `caller.subject`.
3. Call `workspace_create` with `{"name": "mcp"}`.
4. Call `workspace_member_add` with `{"workspace": "mcp", "subject": "<caller.subject>", "role": "admin"}`.
5. Remove `openshell-admin` again. Its tokens renew within minutes. Re-check with `gateway_status`.

### 3. The Secret

```bash
TLS=$(kubectl -n mcp-openshell get secret openshell-client-tls -o json)
kubectl -n mcps create secret generic openshell-mcp-secrets \
  --from-literal=OPENSHELL_CA_CERT="$(jq -r '.data["ca.crt"]' <<<"$TLS" | base64 -d)" \
  --from-literal=OPENSHELL_CLIENT_CERT="$(jq -r '.data["tls.crt"]' <<<"$TLS" | base64 -d)" \
  --from-literal=OPENSHELL_CLIENT_KEY="$(jq -r '.data["tls.key"]' <<<"$TLS" | base64 -d)" \
  --from-literal=OPENSHELL_OIDC_CLIENT_SECRET='<the client secret>'
kubectl -n mcps label secret openshell-mcp-secrets app.kubernetes.io/name=openshell-mcp app.kubernetes.io/part-of=mcp-store
```

If the gateway's TLS bundle is ever regenerated, reinstall OpenShell for MCP (it re-copies the bundle to its sandboxes), then recreate this Secret and restart the pod: `kubectl -n mcps rollout restart deploy/openshell-mcp`.

### 4. Publish

MCP Store → **Publish MCP → Import JSON** → `publish-manifest.example.json`, after setting `OPENSHELL_OIDC_ISSUER` to the realm's public URL. Tick **Also install after publish**. Or use the API: `curl -d @publish-manifest.example.json .../api/mcp/publish`.

### 5. Check

Connect a client and call `gateway_status`. Expect `healthy: true` and `caller.roles` containing `openshell-user`. The `gateway` part shows `PERMISSION_DENIED` for the user role, which is expected. The pod log names any bad setting: `kubectl -n mcps logs deploy/openshell-mcp`.

| Symptom | Cause |
|---|---|
| `UNAVAILABLE: failed to connect` | Gateway NetworkPolicy (prerequisite 1), or a wrong `OPENSHELL_ENDPOINT` |
| `UNAUTHENTICATED` / `token exchange failed` | Client secret, issuer URL, audience mapper, or Keycloak not reachable from the pod |
| `PERMISSION_DENIED` | The role or workspace membership (steps 1 and 2) |
| `sandbox_create`: DEADLINE_EXCEEDED, "more CPU or memory than the sandbox area allows" | Asked for more than 4 CPU / 8Gi, or the area is full (10 CPU / 20Gi in total): `kubectl -n mcp-sandbox get events` |
| A site the policy allows still times out | The outer fence allows only public addresses on 80/443 (`supervisor-fence.yaml` of OpenShell for MCP) |
| Sandbox stays `provisioning`, `ConfigurationPending` | Its pod cannot start. Usually the image cannot be pulled: `kubectl -n mcp-sandbox describe pod <workspace>--<name>`. The gateway's default sandbox image must be pullable, or pass `image` to `sandbox_create`. |

## Uninstall

Uninstall it from the MCP Store, then delete the Secret (`kubectl -n mcps delete secret openshell-mcp-secrets`) and the Keycloak client. Its workspace and sandboxes stay in OpenShell: delete them first with `sandbox_delete` and `workspace_delete` if the removal is final.

See [ENV.md](./ENV.md) for every setting.
