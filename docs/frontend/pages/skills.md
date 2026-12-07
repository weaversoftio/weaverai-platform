# Skills pages

This is the UI for the platform's Agent Skills product feature — for how that feature works end-to-end (staging, publishing, the Open WebUI bridge tool, progressive disclosure, attachments) see [backend/routers/skills.md](../../backend/routers/skills.md), not duplicated here. This doc only covers the frontend routes/components.

**Feature-flagged**: the entire Skills sidebar section and its routes only render when `useFeatures().skillsEnabled` is true (backend `SKILLS_FLAG`, surfaced via `GET /api/config` → `skills_enabled`). The Marketplace tab additionally requires `skillsMarketplaceEnabled` (`skills_marketplace_enabled`, itself already ANDed with `skills_enabled` on the backend); the Sources tab additionally requires `isAdmin`.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/skills` | redirect → `/skills/installed` | |
| `/skills/installed/:skillName` | `SkillDetail` | Per-skill detail: overview (rendered `SKILL.md`), files (`SkillFileTree`), attachments (`AttachSkillPanel`), versions. Kept as a **top-level** route rather than nested under `/categories` — a comment in `App.tsx` notes `Layout`'s fullscreen-iframe treatment for certain two-segment `/categories/*` paths would otherwise swallow this page |
| `/skills/:tab` | `SkillsPage` | Tab container; `:tab` ∈ `installed` \| `marketplace` \| `sources`, invalid/disallowed tabs redirect to `/skills/installed` |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Skills/` |
| Backend router | `skills.py` (`/api/skills/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/skills.py` |

## Key UI flows

- **Installed tab** (`InstalledSkills.tsx`): lists skills via `listSkills()`, with client-side search and source (upload/marketplace/seed) / attachment filters; admins get an "Upload skill" button.
- **Upload → stage → preview → confirm**: `UploadSkillModal` uploads a tarball, which stages it server-side and returns a `SkillPreview`; `ImportSkillModal` then shows the file tree + rendered `SKILL.md` + warnings before the user confirms publish — this two-step stage/confirm UI is the frontend half of the mandatory stage → preview → confirm flow described in [backend/routers/skills.md](../../backend/routers/skills.md).
- **Marketplace tab** (`MarketplaceBrowser.tsx`): same stage → preview → confirm pattern, but importing from a configured git source instead of an uploaded file; status comes from `getMarketplaceStatus()` (`enabled`/`online`/`sources_count`/`last_error`).
- **Sources tab** (`SkillSourcesPanel.tsx`, admin-only): manage the git marketplace sources the Marketplace tab pulls from.
- **Detail page** (`SkillDetail.tsx`): loads `getSkill`, `getSkillVersions`, `getSkillTree` in parallel; `AttachSkillPanel` toggles the skill's attachment (visibility to the Open WebUI bridge tool) without any Open WebUI redeploy, per the allowlist model in [backend/routers/skills.md](../../backend/routers/skills.md); admins can delete a skill or a specific version.
