# Skills

Agent Skills upload/import, browse, and Open WebUI attachment API. In brief: uploads and marketplace imports are staged and previewed before an explicit confirm; `openwebui_bridge.py` pushes a Tool into Open WebUI that lists and loads skills on demand (progressive disclosure); only skills attached to an instance (the allowlist) are visible to it.

**Mounted at:** `/api/skills`

**Feature flag:** `SKILLS_FLAG` (`settings.skills_flag`) — router not
registered at all when off (404s, not 403s). `SKILLS_MARKETPLACE_ENABLED`
separately gates only the marketplace subtree (git-repo browsing/import);
upload and the bundled seed skills work either way.

## Code map

- Backend: `backend/app/api/skills.py`, `backend/app/services/skill_catalog.py`, `backend/app/services/skill_marketplace.py`, `backend/app/services/openwebui_bridge.py`
- Frontend: `frontend/src/pages/Skills/`
- MCP tool: `mcp/src/waip_mcp/tools/skills.py`

## Endpoint reference

| Method & path | Purpose |
|---|---|
| `GET /api/skills` | List installed skills (search by `q`/`tag`) |
| `POST /api/skills/upload` | Stage an uploaded `.tar.gz`/`.tgz`/`.tar`, return a preview (nothing published yet) |
| `POST /api/skills/import` | Publish a previously staged bundle by `staging_token` |
| `GET /api/skills/marketplace/status` | Browse/offline/no-sources state (always 200) |
| `GET/POST /api/skills/marketplace/repos` | List / add a marketplace source repo |
| `PATCH/DELETE /api/skills/marketplace/repos/{id}` | Update / remove a source repo (curated sources can't be deleted, only disabled) |
| `GET /api/skills/marketplace/repos/{id}/skills` | Browse a source repo's skill index |
| `POST /api/skills/marketplace/preview` | Stage one skill from a source repo for review |
| `GET/POST /api/skills/instances` | List / upsert an Open WebUI instance registration |
| `POST /api/skills/instances/{id}/bootstrap-key` | Mint an Open WebUI API key from admin credentials (not stored) |
| `POST/DELETE /api/skills/instances/{id}/tool` (`/sync-tool`, `/tool`) | Push / remove the bridge Tool on that instance |
| `GET/POST /api/skills/instances/{id}/attachments`, `DELETE .../attachments/{skill_name}` | List / attach / detach a skill for that instance |
| `GET /api/skills/bridge/status` | Whether Open WebUI is installed + instance list (never errors) |
| `GET /api/skills/agent/list`, `/agent/{name}`, `/agent/{name}/file` | Called by the pushed Open WebUI tool itself (viewer-role `wpat_` token bound to one instance) — progressive disclosure |
| `GET /api/skills/{name}/versions`, `/{name}/tree`, `/{name}/file`, `/{name}` | Human-facing per-skill browse (must stay after the static paths above — see the router's own route-ordering comment) |
| `PATCH /api/skills/{name}` | Edit the WeaverAI overlay (tags/roles/approval) on the latest version |
| `DELETE /api/skills/{name}`, `/{name}/{version}` | Delete a skill / one version (blocked while attached) |

## Auth / RBAC

`/api/skills` is in the middleware's `viewer_allowed_prefixes`, and the router
itself relies on that: writes are non-GET and thus structurally admin-only via
the middleware, with no per-route dependency needed. The `/agent/*` subtree is
the deliberate exception — it authenticates via a bridge-bound `wpat_` service
token instead of a human session, and `_reject_bridge_token()` blocks that
same bridge token from being used on the human-facing GET routes.
