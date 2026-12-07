# Feedback

In-app feedback: any signed-in user (viewers included) sends a bug, idea or question from the avatar menu; admins list it and set a status.

**Mounted at:** `/api/feedback`

## Code map

- Backend: `backend/app/api/feedback.py`, `backend/app/services/feedback_service.py` (rate limits, storage, notification mail), `backend/app/services/mail_service.py` (shared SMTP helpers), model `Feedback` (table `feedback`) and `Feedback*` schemas in `backend/app/schemas.py`
- Frontend: `frontend/src/components/Feedback/FeedbackDialog.tsx` (opened from the avatar menu), `frontend/src/pages/Management/ManagementFeedback.tsx` (admin tab)
- Settings: recipients are the admin-saved list (`GET`/`PUT /api/feedback/settings`, admin only; Management → Platform), otherwise `FEEDBACK_NOTIFY_TO`, plus the `SMTP_*` settings (`backend/app/config.py`)

## Endpoint reference

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /api/feedback` | any signed-in user, viewers included | Submit feedback; returns `201 {"status": "received"}` |
| `GET /api/feedback?limit=50&status=new` | admin only | List stored feedback, newest first (`limit` 1-500, default 50; optional `status` of `new`, `replied` or `closed`, anything else returns 422); returns `{"items": [...]}` with `id`, `type`, `message`, `username`, `role`, `reply_email`, `context`, `status`, `email_sent`, `created_at` |
| `PATCH /api/feedback/{id}` | admin only | Set the status with `{"status": "new" \| "replied" \| "closed"}`; returns the updated item, 404 for an unknown id |

## Request shape

`FeedbackCreate` (unknown fields are rejected, strings are stripped):

- `type` (required): `bug`, `idea` or `question`
- `message` (required, 1-2000 chars, line breaks allowed, other control characters rejected; whitespace-only is rejected)
- `reply_email` (required, 3-254 chars, must look like an address, no line breaks or control characters). The user enters it (the dialog pre-fills the account email) and it is NOT verified
- `context` (optional): `page` (max 200), `version` (max 40), `browser` (max 200), each single line; the dialog sends them only when "Include page, version and browser" is ticked

## Identity

`username` and `role` are taken from the token (the same actor label the audit trail uses; `unknown` when none), never from the body. A body carrying `username` or `role` is rejected as an unknown field.

## Storage

Every accepted submission is stored in the `feedback` table (created by `create_all`) with `status=new` and `email_sent=false`. `context` is stored as JSON text. The status is set by hand by an admin; nothing changes it automatically.

## Rate limits

DB-backed, counted over a rolling 1 hour window on stored rows: 5 per user and 100 overall. Over either limit the response is `429`.

## Email

After the row is stored, a background task emails it and sets `email_sent=true`:

- Recipients (`feedback_service.recipients`): the list saved by an admin wins, otherwise `FEEDBACK_NOTIFY_TO`. Sender and transport come from the `SMTP_*` settings
- Fixed subject `WeaverAI Platform feedback (<type>)`; `Reply-To` is the user-entered `reply_email`. The body lists type, user and role, reply address (marked as entered by the user, not verified), page, version, browser, received time (UTC) and the message
- Skipped when there are no recipients or SMTP is not configured; the row stays stored with `email_sent=false`
- A send failure is logged and never fails the submit

## Admin tab

Management → Feedback (admin only, see `frontend/pages/management.md`) lists the latest items with date, type, user, message, reply address and a status dropdown (`new`, `replied`, `closed`). A "Reply" link opens the admin's mail client with `mailto:<reply_email>?subject=Re: your WeaverAI Platform feedback (<type>)`. The address is percent-encoded with only `@` left literal and the subject is URL-encoded, so a crafted address cannot add `mailto` parameters (such as `cc` or `body`). A hint shows when mail is not set up (SMTP not configured or no recipients), since then feedback is saved but not emailed.

## Auth

`POST /api/feedback` is the one write a viewer may make: `authz_middleware` in `main.py` lets a viewer through on method `POST` and the EXACT path `/api/feedback`. A trailing slash, `PATCH`, `GET` and every other write stay `403` for viewers. The list and status routes check for admin in the router (`403` for viewers).

## Error mapping

| Status | Cause |
|---|---|
| 201 | Accepted |
| 422 | Validation failure (bad type, empty or too long message, bad email, line breaks, unknown field, bad `status` filter or `limit`) |
| 429 | Per-user or overall hourly limit reached |
| 401 | No token |
| 403 | Viewer calling the list or status route, or any other viewer write |
| 404 | `PATCH` on an unknown id |
| 500 | Storage failure; generic body, no details leaked |

## MCP

None of the routes is an `mcp/` tool: the list holds personal data. `mcp/scripts/sync_from_openapi.py` excludes `/api/feedback` (`EXCLUDED_PATH_PREFIXES`), so a sync run never emits tools for it.
