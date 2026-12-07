# Documentation (`Installation/apps/documentation/`)

Manage documentation components (`category.yaml`).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `dcs` | Document Compliance System — full suite including a Django API, Admin Panel, and Compliance Tool. | yes | `NAMESPACE`, `BACKEND_RELEASE`, `FRONTEND_RELEASE`, `TOOL_RELEASE`, `DCS_API_HOSTNAME`, `DCS_UI_HOSTNAME`, `DCS_TOOL_HOSTNAME` | [pipeline.yaml](../../Installation/apps/documentation/dcs/pipeline.yaml) |
| `platform-docs` | The WeaverAI Platform's own documentation site — this `docs/` tree rendered as a static, searchable MkDocs site. | yes | `NAMESPACE`, `RELEASE_NAME`, `HTTPROUTE_HOSTNAME` | [pipeline.yaml](../../Installation/apps/documentation/platform-docs/pipeline.yaml), [README.md](../../Installation/apps/documentation/platform-docs/README.md) |

## Notes

- `dcs` sets `auto_install: false` in its `pipeline.yaml`, with the comment:
  "Excluded from the default common-bs bootstrap (its images live in a
  private registry that isn't present in internet-mode installs). Install
  manually if needed." It is the only component in this repo's catalog
  observed to opt out of automatic bootstrap this way.
- `platform-docs` is unrelated to `dcs` — it just happens to share the
  "documentation" category because that's where a documentation-serving
  component belongs. Its image (`weaverai-registry.local/weaverai/platform-docs`)
  is built from this repo's own `docs/` tree; see its `README.md` for the
  rebuild/republish workflow (manual, no CI wiring yet).

## See also

- [overview.md](overview.md) for the pipeline/category schema, `auto_install`, and the install flow.
