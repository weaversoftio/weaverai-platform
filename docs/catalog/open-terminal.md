# Open Terminal

Per-user sandbox terminals for Open WebUI. The operator watches `Terminal` CRs; the orchestrator provisions a pod per user and proxies file/command traffic. Open WebUI talks to the orchestrator as an **Admin → Integrations → Open Terminal** connection (not Personal settings).

Manifest: [`Installation/apps/chat/open-terminal/open-terminal.yaml`](../../Installation/apps/chat/open-terminal/open-terminal.yaml)  
Catalog pipeline: [`pipeline.yaml`](../../Installation/apps/chat/open-terminal/pipeline.yaml) · Helm defaults: [`values.yaml`](../../Installation/apps/chat/open-terminal/values.yaml)

Requires **Open WebUI v0.11+**. Catalog Open WebUI is still 0.9.5 unless you upgraded the chat UI separately.

## Apply

```bash
kubectl apply -f Installation/apps/chat/open-terminal/open-terminal.yaml
```

Replace placeholders before apply (or rely on the catalog install, which substitutes Helm values). Default namespace is `platform`.

## Placeholders

| Placeholder | Meaning | Example |
|---|---|---|
| `weaverai-registry.local` | In-cluster Zot / OCI registry host | `registry.example.com:443` |
| `example-node` | `nodeSelector` `kubernetes.io/hostname` | your node name |
| `open-terminal.example.com` | HTTPRoute hostname | `open-terminal.example.com` |
| `REPLACE_ME_API_KEY` | Shared Bearer key in secret `open-terminal-api-key` | random 32-char hex |

Do not leave sandbox images on `ghcr.io`. Nodes without internet access cannot pull from GitHub Container Registry (`ImagePullBackOff` / `i/o timeout`).

## Images

| Role | Image (defaults) |
|---|---|
| Operator | `weaverai-registry.local/open-webui/terminals-operator:latest` |
| Orchestrator | `weaverai-registry.local/open-webui/terminals:latest` |
| User sandbox | `weaverai-registry.local/open-webui/open-terminal:0.11.34-slim` (`TERMINALS_KUBERNETES_IMAGE`) |

`TERMINALS_KUBERNETES_IMAGE` must always have a value. If it is empty, new sandboxes fall back to `ghcr.io/open-webui/open-terminal:latest`.

## What the manifest deploys

- Namespace `platform` (no-op if it exists)
- CRD `terminals.openwebui.com`
- ServiceAccount, ClusterRole, ClusterRoleBinding `open-terminal` / `open-terminal-operator`
- Secret `open-terminal-api-key` (key `api-key`)
- Deployments `open-terminal-operator`, `open-terminal-orchestrator`
- Service `open-terminal-orchestrator` (`ClusterIP` `:8080`)
- PVC `open-terminal-orchestrator-data` (policy store)
- ConfigMap `open-terminal-ensure-policy` — on orchestrator start, upserts policy id `open-terminal` with the sandbox image
- HTTPRoute on Gateway `weaverai-gateway-fabric`

In-cluster orchestrator URL:

`http://open-terminal-orchestrator.platform.svc:8080`

## Open WebUI Integration

Use **Admin Panel → Settings → Integrations → Open Terminal** (top Admin nav). Personal → Integrations stores a user/direct connection; Open WebUI 0.11 then looks up the URL as a terminal id and chat fails with `Terminal server 'http://…' not found`.

| Field | Value |
|---|---|
| Name | Open Terminal |
| ID | `open-terminal` (UI may lock this) |
| URL | `http://open-terminal-orchestrator.platform.svc:8080` |
| Policy ID | `open-terminal` — do not clear; the UI often hard-codes it |
| Image | same as `TERMINALS_KUBERNETES_IMAGE` (Zot), **not** `ghcr.io/…` |
| Auth | Bearer, value of secret `open-terminal-api-key` / `api-key` |

Save, then **Refresh Terminals**. In chat, pick the terminal under **System**. After save, DevTools should show `POST /api/v1/configs/terminal_servers`, not `POST /api/v1/users/user/settings/update`.

Policy ID `open-terminal` makes Open WebUI call `/p/open-terminal/…` on the orchestrator. That policy is created by the ensure-policy script from `TERMINALS_KUBERNETES_IMAGE`. If the policy is missing you get `Policy 'open-terminal' not found` and Files 504s.

Catalog install can also set Open WebUI env `TERMINAL_SERVER_CONNECTIONS` (system connection with `policy_id: open-terminal`) when `OPEN_WEBUI_RELEASE` exists as a StatefulSet.

## Pipeline vars

| Var | Default | Purpose |
|---|---|---|
| `RELEASE_NAME` | `open-terminal` | Helm release name |
| `NAMESPACE` | `platform` | Install namespace |
| `TERMINALS_API_KEY` | empty (auto) | Shared Bearer key |
| `OPEN_WEBUI_NAMESPACE` | `platform` | Existing Open WebUI namespace |
| `OPEN_WEBUI_RELEASE` | `open-webui` | Optional auto-connect target |

## Persistence (per-user PVC)

Policy `open-terminal` should include `storage` + `storage_mode: per-user` (see `ensure_policy.py` in `open-terminal.yaml`). Omit `storage` ⇒ ephemeral sandboxes (`persistence.enabled: false`).

When enabled, the operator creates `terminal-<id>-pvc` and mounts it at **`/home/user`** (path is fixed; not Keycloak username).

Map PVC → person via Open WebUI user UUID:

```bash
kubectl -n platform get terminals \
  -o custom-columns=TERMINAL:.metadata.name,USER_ID:.spec.userId,PERSIST:.spec.persistence.enabled,PVC_SIZE:.spec.persistence.size
kubectl -n platform get pvc -l app.kubernetes.io/managed-by=terminals
# USER_ID → name/email: Open WebUI Admin → Users (or query OWUI DB table "user")
```

PVC is created only when the Terminal CR is **created** with `persistence.enabled: true`. Patching an existing ephemeral CR does not attach a PVC — delete the Terminal CR and Refresh Terminals (or recreate the CR).

## Checks

```bash
kubectl -n platform get deploy,svc,terminals
kubectl -n platform get terminals -o custom-columns=NAME:.metadata.name,USER:.spec.userId,IMAGE:.spec.image,PHASE:.status.phase
```

A user sandbox should be **Running** with the Zot image. `user=system` is the orchestrator’s own terminal, not the logged-in Open WebUI user — Files uses the user’s CR (`spec.userId` = their Open WebUI id).

From the Open WebUI pod, orchestrator `/health` should return quickly (`{"status":true}`). Sandbox Service is port **8000**; `/health` there is `{"status":"ok"}`. Orchestrator APIs (`/files/list`, `/policies`) require header `X-User-Id` (the Open WebUI user id).

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Terminal server 'http://…' not found` | Personal Integration; id is the URL | Admin Integrations + system connection |
| `Terminal server 'open-terminal' is unavailable` | Policy missing, sandbox not Ready, or ImagePullBackOff | Ensure policy; Zot image on Integration **and** `TERMINALS_KUBERNETES_IMAGE` |
| `ImagePullBackOff` on `ghcr.io/…` | Integration Image or empty env defaulted to GitHub | Set both to the Zot `open-terminal:0.11.34-slim` ref; delete Pending CRs; Refresh Terminals |
| Files spinner / nginx **504** on `/api/v1/terminals/open-terminal/api/config` | Orchestrator waiting on a Pending user sandbox | User CR must be Running on Zot; drop extra Pending CRs |
| `Policy 'open-terminal' not found` | Policy ID set, policy never upserted | Restart orchestrator (postStart) or PUT `/api/v1/policies/open-terminal` with the Zot image |
| Policy ID field cannot be cleared | By design | Keep `open-terminal`; fix the policy, not the field |

## See also

- [chat.md](chat.md) — Open WebUI catalog component
- [Installation/apps/chat/open-webui/README.md](../../Installation/apps/chat/open-webui/README.md)
- Upstream: [Open WebUI Terminals](https://docs.openwebui.com/features/open-terminal/terminals/)
