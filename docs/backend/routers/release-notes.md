# Release notes

A single read-only endpoint serving the platform changelog from a JSON file
baked into the backend image, so it's available regardless of catalog PVC
state.

**Mounted at:** `/api/release-notes`

## Code map

- Backend: `backend/app/api/release_notes.py`
- Frontend: `frontend/src/pages/ReleaseNotes/`
- MCP tool: none identified in `mcp/src/waip_mcp/tools/`.

## Key endpoints

| Method & path | Purpose |
|---|---|
| `GET /api/release-notes` | Return `{current_version, releases: [...]}` parsed from the release-notes JSON file |

## Notes

- The file path is `WEAVERAI_RELEASE_NOTES_PATH` if set, else
  `app/data/release-notes.json` bundled in the image. Any read/parse failure
  (missing file, bad JSON) degrades to `{"current_version": "0.0.0", "releases": []}`
  rather than erroring.
- `get_current_version()` from this module — "the top entry's version is the
  canonical platform version" — feeds `main.py`'s `FastAPI(version=...)` and
  `/api/config`'s `platform_version` field, so this file is the single source
  of truth for the platform's displayed version number, not just the
  changelog UI.

## Services

No dedicated service module — the router reads/parses the JSON file directly.

## Auth / RBAC

`/api/release-notes` is in the middleware's `viewer_allowed_prefixes` and the
route has no explicit dependency, so it's readable by any authenticated
caller including viewers (consistent with it being non-sensitive changelog data).
