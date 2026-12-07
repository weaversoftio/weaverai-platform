# Shared Templates (`Installation/apps/_shared/`)

Catalog-wide assets that don't belong to any single component category.
Excluded from the generic category list
(`CATALOG_NON_CATEGORY_TOP_LEVEL` includes `_shared`, and `skills` too since
it's nested reasoning for the writable skills store — see
`backend/app/catalog_paths.py`). Resolved via `get_catalog_root() / "_shared"`
plus the dedicated helpers below.

## Contents

| Path | Purpose | Consumed by |
|---|---|---|
| `generic-app-chart/generic-app-chart-0.1.1.tgz` | Shared Helm chart (Deployment + Service only; HTTPRoute is a sibling static file applied via a separate `apply_yaml` pipeline step) for agent-published apps. | `backend/app/services/app_catalog.py` (`get_generic_app_chart_path()`), used by dev-mcp's `project_create`/CI-driven installs into the `custom` category (default namespace `apps`). |
| `mcp-server-chart/mcp-server-0.1.2.tgz` | Shared Helm chart for MCP Store entries (`http`/`stdio`/`custom-built` kinds). | `backend/app/services/mcp_catalog.py` (`get_mcp_chart_path()`), used when deploying image-kind entries under `apps/mcp/` — see [mcp-store.md](mcp-store.md). |
| `skills/` | Bundled, read-only seed Agent Skills shipped with the apps catalog (available without the git marketplace), resolved via `get_skills_seed_root()`. Copied/synced into the writable skills store (`<catalog>/skills`, outside `_shared`) by `sync_seed_skills` at startup. | The Agent Skills system (`SKILLS_FLAG`) — delivered to Open WebUI via the pushed bridge tool described in [backend/routers/skills.md](../backend/routers/skills.md). |

### Bundled seed skills (`_shared/skills/`)

| Skill | Description (from `SKILL.md` frontmatter) |
|---|---|
| `helm-values-review` | Use when reviewing or editing a Helm `values.yaml` before installing or upgrading a chart, especially on the WeaverAI platform catalog — checks resources, storage, probes, secrets, and image pinning. |
| `keycloak-user-permissions` | Grant or revoke WeaverAI SSO app access via Keycloak weaverai-realm groups. |
| `kubectl-triage` | Use when a Kubernetes workload is unhealthy (crash-looping, stuck Pending, failing readiness, stalled rollout) — an ordered triage procedure with specific `kubectl` commands per step. |
| `weaverai-platform-tour` | Use when a question is about the WeaverAI platform itself — where a feature lives in the UI, what a component category means, how installs work — orients before searching the interface. |

## Notes

- Both `get_mcp_chart_path()` and `get_generic_app_chart_path()` glob for
  the newest `*-<version>.tgz` in their respective `_shared` directories and
  raise `FileNotFoundError` if none is packaged — these charts must ship
  with the AppsBundle for MCP Store installs / agent-published app installs
  to work at all.
- The unpacked chart *sources* for `generic-app-chart` and `mcp-server-chart`
  also exist under `Installation/core/` (see
  [core-bundles.md](core-bundles.md)), but per `catalog_paths.py`'s own
  comments the backend only ever reads the packaged `.tgz` copies here in
  `_shared/`.

## See also

- [mcp-store.md](mcp-store.md) — where the `mcp-server` chart is used.
- [core-bundles.md](core-bundles.md) — the chart-source copies under `Installation/core/`.
- [backend/routers/skills.md](../backend/routers/skills.md) — the Skills flow (stage → preview → confirm, Open WebUI bridge tool) that consumes `_shared/skills/`.
