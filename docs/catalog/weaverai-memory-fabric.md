# WeaverAI Memory Fabric (`Installation/apps/chat/weaverai-memory-fabric/`)

Control panel + coding-agent proxy for shared team memory (skills, wiki, code graph, chat memory). Upstream product: [WeaverAI-Memory-Fabric](https://github.com/weaversoftio/WeaverAI-Memory-Fabric).

Replaces the older in-cluster Helm release named `agent-memory` (namespace `apps`). New installs use release/namespace `memory-fabric` and hostnames under `weaverai-memory-fabric*.platform.example.com`.

## Layout

| File | Role |
|------|------|
| `pipeline.yaml` | Vars + install/uninstall steps (`ensure_namespace`, `apply_chart`, admin-key bootstrap, HTTPRoutes) |
| `chart-0.1.8.tgz` | Packaged Helm chart (`weaverai-memory-fabric`) |
| `values.yaml` | `$VAR` overlays for images, LLM, SSO, storage |
| `httproute.yaml` | Panel route (literal name `memory-fabric-panel-route`) + proxy route |
| `README.md` | Operator notes (OIDC secret, Keycloak client, repackage) |

## Notable defaults

- Images: `<registry>/apps/weaverai-memory-fabric-{core,hub,proxy}:…`
- Keycloak client id stays `agent-memory` (existing IdP client); secret name is `memory-fabric-oidc`
- `SSO_DEFAULT_TEAM` empty — SSO users are not auto-joined to a team
- WAIP identity audience default `mcp:memory-mcp` (MCP Store entry name, when present)

## See also

- [chat.md](chat.md) — category table
- Component [README.md](../../Installation/apps/chat/weaverai-memory-fabric/README.md)
