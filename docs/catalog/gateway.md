# Gateway (`Installation/apps/gateway/`)

`apps/gateway/` has no `category.yaml` and is deliberately excluded from the
generic component-category list (`CATALOG_NON_CATEGORY_TOP_LEVEL` in
`backend/app/services/component_service.py` includes `"gateway"`); it is
surfaced through its own dedicated backend router
(`app/api/gateway_components.py`) instead of the generic components API.

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `litellm` | AI Gateway — OpenAI-compatible proxy that routes requests across model providers and local inference endpoints. | yes | `RELEASE_NAME`, `NAMESPACE` (default `inference`), `HTTPROUTE_HOSTNAME` | [pipeline.yaml](../../Installation/apps/gateway/litellm/pipeline.yaml) |

## Notes

- `litellm` installs into the `inference` namespace by default (unlike most
  other components, which default to `platform`), reflecting its role as an
  inference-facing gateway rather than a general platform app.
- `database/wrenai`'s `values.yaml` configures `litellm_llm` /
  `litellm_embedder` as its model/embedding providers — a verified
  cross-category consumer of this gateway (see
  [database.md](database.md)).

## See also

- [overview.md](overview.md) for why `gateway` is excluded from the generic category list, and the pipeline/install-flow schema.
