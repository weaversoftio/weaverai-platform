# Release notes page

Displays the platform's changelog and marks the current version "seen" so the top-bar new-version badge clears.

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/release-notes` | `ReleaseNotesPage` | Renders one `ReleaseCard` per release |

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/ReleaseNotes/` |
| Backend router | `release_notes.py` (`/api/release-notes`) |
| MCP tool file | none observed — not part of the MCP tool surface |

## Key UI flows

- Fetches once on mount via `getReleaseNotes()` (`services/api/index.ts`, not a domain module of its own — defined inline in the barrel file), which returns `{ releases: [...], current_version }`.
- Each release is `{ version, title, date?, highlights?, changes?: { type, text }[] }`; `changes[].type` (`added`/`changed`/`fixed`/`removed`) is mapped to a label and colored tag via `TYPE_LABELS`.
- On successful load, calls `markVersionSeen(data.current_version)` (`utils/releaseNotes.ts`) — this is what the sidebar/top-bar `WhatsNewModal`/badge logic reads to know whether the user has already seen the latest release notes.

No feature-flag dependency.
