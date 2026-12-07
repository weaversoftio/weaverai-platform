# Platform Assistant

Admin-only floating chat widget backed by the platform's own LiteLLM gateway
by default, or an admin-configured custom OpenAI-compatible endpoint (model,
`api_base`, API key — see Settings below). Tool-calling parity against the
`mcp/` (waip-mcp) tool catalog, gated behind explicit human approval for
mutating tool calls.

**Mounted at:** `/api/assistant`

**Feature flag:** `ASSISTANT_FLAG` (`settings.assistant_flag`) — router not
registered at all when off (404s). See [feature-flags.md](../../architecture/feature-flags.md).

**Auth:** every route depends on a router-level `require_admin` — deliberately
**not** in `main.py`'s `viewer_allowed_prefixes`, so non-admins already 403 at
the RBAC middleware before reaching the router; the dependency is defense in
depth only.

## Code map

- Backend: `backend/app/api/assistant.py`, `backend/app/services/assistant_service.py` (orchestration loop), `assistant_tools.py` (tool catalog + risk classification), `assistant_tool_domains.py` (domain grouping for the on/off toggles), `assistant_external_mcp.py` (dev-mcp SDLC tool bridge), `assistant_task_poller.py` (background scheduled-task runner)
- Frontend: `frontend/src/components/AssistantWidget/` (bubble/panel/messages), `frontend/src/pages/AssistantSettings/`, `frontend/src/contexts/AssistantContext.tsx`, `frontend/src/services/api/assistant.ts`
- MCP tool: none — the Assistant is a *consumer* of the `mcp/` tool catalog (via `assistant_tools.py`'s catalog builder), not something exposed to MCP agents itself.

## Endpoint reference

| Method & path | Purpose |
|---|---|
| `GET /api/assistant/models` | List models from the LiteLLM gateway (502 if gateway unavailable/not installed) |
| `GET/PUT /api/assistant/settings` | Model override, extra system prompt, custom OpenAI-compatible endpoint (`api_base`/API key, encrypted at rest via `registry_credentials_service.encrypt_secret`), tool-domain/tool-level on-off overrides, MCP Store toggle |
| `GET /api/assistant/tool-catalog` | The resolved tool catalog (post domain/tool overrides) the model will see next turn |
| `GET/PUT /api/assistant/skills` | Which Agent Skills the Assistant may load (allowlist over the Skills catalog) |
| `GET/POST /api/assistant/conversations` | List / create a conversation (owned per-user) |
| `GET/DELETE /api/assistant/conversations/{id}` | Get (with messages/actions) / delete a conversation |
| `POST /api/assistant/conversations/{id}/messages` | Send a user message; 202s and runs the turn on a background thread; 409 if an earlier action is still pending approval |
| `POST /api/assistant/conversations/{id}/stop` | Cooperative stop — sets `stop_requested`, checked at the orchestration loop's next checkpoint; harmless no-op if nothing is running |
| `GET /api/assistant/conversations/{id}/stream` | SSE stream of new messages/action state for the widget |
| `POST /api/assistant/actions/{id}/approve`, `/reject` | Resolve a pending mutating-tool-call approval |
| `GET/POST /api/assistant/tasks`, `GET/PUT/DELETE /api/assistant/tasks/{id}` | Scheduled/background assistant tasks (run by `assistant_task_poller.py`, each with its own minted service token) |

## Orchestration notes

- **Approval gating:** tool calls are classified (`assistant_tools.classify_tool`,
  by endpoint HTTP method or source inspection) as read-only vs mutating.
  Mutating calls create a pending `AssistantAction` row and block the turn
  until a human calls `/approve` or `/reject` — never auto-executed.
- **Tool catalog:** built once per `AssistantSettings.catalog_version` and
  cached (`assistant_tools.get_catalog` / `reset_catalog_cache`); bumping
  `catalog_version` (any settings PUT that touches domain/tool overrides or
  `mcp_store_enabled`) invalidates it on the next call. The catalog is capped
  under OpenAI's 128-tool limit — keep that in mind when extending it.
- **Stop button:** cooperative, not preemptive — `stop_conversation` only sets
  a flag; the in-flight turn observes it at its own checkpoints
  (`assistant_service._check_and_clear_stop`). A stale flag from a Stop click
  after the turn already finished is cleared at the start of the *next* turn
  (`post_message`), not left to leak into it.
- **Tool-call protocol constraint:** a new message cannot be posted while an
  action is pending (409) — OpenAI/LiteLLM's protocol requires every
  `tool_call_id` in the preceding assistant message to have a matching
  tool-role reply before the next completion call; starting a new turn early
  would permanently break that conversation's completions.
- **Custom endpoints:** when `custom_api_base`/`custom_api_key_encrypted` are
  set, the Assistant talks to that OpenAI-compatible endpoint directly instead
  of the platform's LiteLLM gateway — see `assistant_service._resolve_model`
  and `litellm_client.py`.
- **System prompt:** assembled per-turn from a base prompt plus, when
  the documentation index `docs/README.md` can be read, its navigation sections
  (`assistant_service._build_system_prompt` / `_extract_nav_sections`;
  a short fallback note is used when the file is absent) plus any admin-set
  `system_prompt_extra`.
- **dev-mcp bridge:** when the SDLC `dev-mcp` app is installed,
  `assistant_external_mcp.py` classifies and proxies its tools into the same
  catalog/approval pipeline as native tools.

## Auth / RBAC

Admin-only end to end (see Auth above). Conversations are further scoped
per-user (`_get_owned_conversation`) — one admin cannot read or act on
another admin's conversation even though both have the `admin` role.
