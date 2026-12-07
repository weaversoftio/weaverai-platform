# Platform Assistant (frontend)

Feature-flagged (`assistantEnabled` from `assistant_enabled`, see `contexts/FeaturesContext.tsx`) and additionally gated on `isAdmin` client-side — `contexts/AssistantContext.tsx` combines both into a single `enabled` flag. Nothing renders, fetches, or mounts when either is false.

## Widget (`components/AssistantWidget/`)

- `AssistantBubble` — floating launcher, mounted by `AssistantProvider` (in `Layout.tsx`) only when `enabled`; toggles `AssistantPanel` open/closed.
- `AssistantPanel` — the chat surface: conversation list, message thread, composer, a gear icon linking to `/assistant/settings`, and connection-state UI (thinking / reconnecting / broken animations) layered over `subscribeToConversation`'s SSE stream.
- `AssistantMessage` — renders one message bubble (user/assistant/tool).
- `ActionApprovalCard` — inline approval UI for a mutating tool call the backend is holding pending human approval (`approveAction`/`rejectAction`); joins with the message stream so a card doesn't orphan itself if approval resolves out of order.
- `assistantErrorContent.ts` — maps backend error shapes to user-facing copy.

`AssistantContext` owns conversation list state (`listConversations`/`createConversation`/`deleteConversation`) and lazily fetches conversations on first open, not on mount — avoids firing admin-only requests when the flag is on but the panel has never been opened.

`services/api/assistant.ts` is the client: `listModels`, `getSettings`/`updateSettings`, `getToolCatalog`, `getSkillsAllowlist`/`updateSkillsAllowlist`, conversation CRUD, `postMessage`, `stopConversation` (best-effort cooperative stop — see backend `assistant_service._check_and_clear_stop`), `approveAction`/`rejectAction`, `subscribeToConversation` (SSE), and `listAssistantTasks`/`createAssistantTask`/`updateAssistantTask`/`deleteAssistantTask` for scheduled tasks.

## Settings page — `/assistant/settings` (`pages/AssistantSettings/`)

`AssistantSettingsPage` — tab shell matching `pages/Management`'s convention, reached via the gear icon in `AssistantPanel`. Client-side viewer gate (checks `localStorage.weaverai_role`; the backend 403s non-admins regardless). Tabs:

- `GeneralTab` — model select, system-prompt-extra textarea, and custom API base + API key fields for pointing the assistant at an admin-configured OpenAI-compatible endpoint instead of the platform's own LiteLLM gateway.
- `ToolDomainsTab` — per-domain enable/disable against the assistant's MCP-derived tool catalog (`getToolCatalog`); sends a minimal `tool_domain_overrides` full-replace map (only keys differing from `default_enabled`).
- `SkillsTab` — allowlist of which installed Agent Skills the assistant may read (`getSkillsAllowlist`/`updateSkillsAllowlist`).
- `TasksTab` — CRUD for scheduled assistant tasks (interval in minutes/hours).
- `N8nTab` — credential/instance settings for the assistant's `n8n_*` tool domain (see `backend/app/api/n8n.py`); workflow/execution browsing itself is assistant-tool-driven, not a dedicated UI here.
- `SetupWizard` — guided first-run flow ("Guided setup" button) that walks General + Tool Domains + Skills in one pass; reuses `ToolDomainsTab`'s `buildDomainOverrides` helper.

## Route

`/assistant/settings` → `AssistantSettingsPage` (not nested under `/categories` or `/management` — a standalone top-level route registered directly in `App.tsx`).
