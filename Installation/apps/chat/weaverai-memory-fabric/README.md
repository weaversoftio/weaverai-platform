# WeaverAI Memory Fabric

Catalog component for the WeaverAI Memory Fabric control panel + proxy (memory-core stays internal).

Source chart and upstream product live in the [WeaverAI-Memory-Fabric](https://github.com/weaversoftio/WeaverAI-Memory-Fabric) repo (`Agent-Memory/deploy/waip/`). This directory is the WAIP-installable packaging: `pipeline.yaml` + `chart-*.tgz` + `values.yaml` + `httproute.yaml`.

## Defaults

| Var | Default |
|-----|---------|
| `RELEASE_NAME` | `memory-fabric` |
| `NAMESPACE` | `memory-fabric` |
| Panel host | `weaverai-memory-fabric.platform.example.com` |
| Proxy host | `weaverai-memory-fabric-proxy.platform.example.com` |
| Images | `weaverai-registry.local/apps/weaverai-memory-fabric-{core,hub,proxy}:…` |
| Keycloak client id | `agent-memory` (legacy client name; keep stable) |
| OIDC secret | `memory-fabric-oidc` (key `client-secret`) |

## Before install

1. Create the OIDC secret in the target namespace (never commit the secret):
   ```bash
   kubectl -n memory-fabric create secret generic memory-fabric-oidc \
     --from-literal=client-secret='…'
   ```
2. Ensure Keycloak client `agent-memory` has redirect URI  
   `https://<panel-host>/api/v1/auth/idp/keycloak/callback` and matching post-logout URIs.
3. Supply a LiteLLM virtual key for `LLM_API_KEY`.

## Repackage chart

Chart source is not kept unpacked here (same pattern as other catalog apps). Rebuild from the Memory Fabric repo, then:

```bash
helm package path/to/chart -d Installation/apps/chat/weaverai-memory-fabric/
mv weaverai-memory-fabric-<ver>.tgz chart-<ver>.tgz
# bump pipeline.yaml version to match
```

## Uninstall note

Data PVCs and `<release>-admin-key` are kept by Helm resource policy. Delete them manually only for a full wipe.
