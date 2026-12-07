# Gateway models

Admin-only API for connecting models (OpenAI, Azure, Bedrock, custom OpenAI-compatible endpoints, ...) to the platform's LiteLLM gateway from the UI.

**Mounted at:** `/api/gateway/models`

## Code map

- Backend: `backend/app/api/gateway_models.py`, `backend/app/services/gateway_models_service.py` (extends `litellm_client.py`, reusing its gateway URL + master-key resolution), `backend/app/services/gateway_catalog.py`, `backend/app/data/gateway_catalog.json`
- Frontend: `frontend/src/pages/Inference/GatewayModelsPanel.tsx`, `GatewayModelModal.tsx`
- The older read-only `GET /api/inference/gateway-models` stays for backward compatibility.

## Endpoint reference

| Method & path | Purpose | LiteLLM call |
|---|---|---|
| `GET /api/gateway/models/catalog` | Providers, their models (with mode) and the credential fields each provider needs | bundled catalog |
| `GET /api/gateway/models` | List models with `model_id`, limits, provider, `has_api_key`, `db_model`; secrets never returned | `GET /model/info` |
| `POST /api/gateway/models` | Create a model | `POST /model/new` |
| `POST /api/gateway/models/test` | Check credentials/endpoint; nothing is persisted | `POST /health/test_connection` |
| `PATCH /api/gateway/models/{model_id}` | Edit credentials and limits (blank secret keeps the stored one); no rename; a no-op edit makes no gateway call | `POST /model/update` |
| `DELETE /api/gateway/models/{model_id}` | Remove; returns 204 | `POST /model/delete` |

## Request shape

`GatewayModelCreate` (also used by `/test`):

- `display_name` (1-128 chars, `^[A-Za-z0-9][A-Za-z0-9._:\-]*$`) - becomes the LiteLLM `model_name`, the alias clients call
- `provider` (str), `model` (str, a catalog id or any custom id)
- `credentials` (`Dict[str, str]`, keys per the provider's catalog fields)
- `limits`: `max_budget` (>= 0), `budget_duration` (`^\d+(s|m|h|d|mo)$`), `rpm` (>= 1), `tpm` (>= 1), all optional
- `mode` (optional)

`GatewayModelUpdate`: optional `credentials`, `limits`. Rename is not supported (LiteLLM's `/model/update` only merges `litellm_params`): delete and re-add the model. A `display_name` in the body is ignored. When nothing is left to change after dropping blank secrets and empty limits, no `/model/update` call is made.

## Auth

Admin only. The router is not in `viewer_allowed_prefixes` in `main.py` and every route also carries `require_admin`, so viewers get 403.

## Secret handling

Credentials are forwarded to the gateway and are never stored by the platform, logged, or returned. Upstream error text is scrubbed of secret values before it reaches the client or logs, including JSON-escaped variants.

## Error mapping

| Status | Cause |
|---|---|
| 409 | Gateway not installed, or duplicate model name |
| 502 | Gateway unreachable or returned 5xx |
| 422 | Validation failure (bad name/limits, unknown credential keys) |
| 404 | Unknown `model_id` |

## Catalog source

The provider registry in `gateway_catalog.py` plus the bundled snapshot `gateway_catalog.json`. Regenerate the snapshot with `cd backend && python -m app.services.gateway_catalog_build`. Every provider also accepts a custom model id.

## Known limitations

- Edit can change limit values but cannot clear a limit back to none (LiteLLM's update merges non-null values). Delete and re-add the model instead.
- `db_model` (from LiteLLM `model_info.db_model`) is `false` for models defined in the gateway config rather than its DB; Edit/Delete only apply to DB-stored models, so the UI hides them for `db_model === false` ("Managed in config").
- `has_api_key` is best-effort: LiteLLM's `/model/info` strips secrets, so it may be false even when a key is set.
- The connection test reports failure when LiteLLM returns `status: error` or `result.error`; limits are not sent to it.
- The connection test uses LiteLLM `/health/test_connection`; when the gateway lacks it, `/test` returns `ok: null` and the UI reports "unsupported".
