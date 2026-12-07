# Automation (`Installation/apps/automation/`)

Manage automation and workflow components (`category.yaml`).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `coworker` | Dashboard with Postgres, FastAPI backend, and nginx-served web UI for desktop client integration. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/automation/coworker/pipeline.yaml) |
| `flowise` | Low-code tool for building LLM applications with a drag-and-drop interface. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/automation/flowise/pipeline.yaml) |
| `n8n` | Workflow automation tool for connecting services and automating tasks via a visual, node-based interface. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/automation/n8n/pipeline.yaml) |

## Notes

- `coworker`'s own `pipeline.yaml` description states it ships with its own
  Postgres — this is a self-contained dependency inside its chart, not a
  link to the standalone `percona-postgres`/`redis` components in the
  `database` category. No verified cross-category dependency was found for
  any of the three components.

## See also

- [overview.md](overview.md) for the pipeline/category schema and install flow.
