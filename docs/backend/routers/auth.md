# Auth

Endpoint reference for `api/auth.py`. This page documents the routes only —
for the conceptual auth flow (JWT vs. Keycloak OIDC session, RBAC middleware
design, service tokens) see **[`docs/architecture/auth-and-rbac.md`](../../architecture/auth-and-rbac.md)**; that's the authoritative source,
not duplicated here.

**Mounted at:** `/api/auth` (public — exempted from `authz_middleware` entirely, along with `/health`, `/`, and `/api/config`)

## Code map

- Backend: `backend/app/api/auth.py`, `backend/app/services/auth_service.py`
- Frontend: `frontend/src/pages/Auth/`, `frontend/src/services/authApi.ts`, `authTokens.ts`
- MCP tool: `mcp/src/waip_mcp/tools/auth.py`, `mcp/src/waip_mcp/tools/service_tokens.py`

## Key endpoints

| Method & path | Purpose |
|---|---|
| `GET /api/auth/config` | Whether SSO (Keycloak) is enabled, local login enabled, Keycloak admin users URL, `password_login_enabled` |
| `GET /api/auth/oidc/start` | Begin the Keycloak OIDC redirect (PKCE + signed state, sets temp cookies) |
| `GET /api/auth/oidc/callback` | OIDC callback: exchanges code for tokens, validates, creates a session, sets the `waip_session` cookie |
| `POST /api/auth/password-login` | Body `{username, password}` (username = email or username). Keycloak ROPC sign-in creating the same session/cookie as the callback. `200 {status: ok, role, username}` / `200 {status: password_change_required}` (no cookie) / `401 Invalid email or password` / `403` disabled / `404` when `KEYCLOAK_PASSWORD_LOGIN_ENABLED` off / `429` rate limit / `503` Keycloak unavailable. Service: `services/password_login_service.py` |
| `POST /api/auth/logout` | Revoke the current session (Keycloak) or access/refresh token (local), return a `logout_url` when SSO is enabled |
| `GET /api/auth/me` | Current identity + role, from session cookie, Keycloak bearer JWT, or local/service opaque token |
| `POST /api/auth/login` | Local username/password login → access + refresh token pair (disabled if Keycloak is enabled and `local_login_enabled` is false) |
| `POST /api/auth/refresh` | Exchange a refresh token for a new access/refresh pair (single-use: the old refresh token is revoked) |
| `POST /api/auth/tokens` | Create a long-lived service token (`wpat_...`), admin only |
| `GET /api/auth/tokens` | List service tokens (name/role/timestamps, not the secret) |
| `DELETE /api/auth/tokens/{id}` | Revoke a service token |

## Session replacement

A successful `POST /api/auth/password-login` or OIDC callback revokes the session behind the incoming `waip_session` cookie before setting the new cookie.

## Notes

- **Three token/identity shapes accepted**, resolved by
  `_get_current_user_from_request()`: a signed `waip_session` cookie (Keycloak
  session), a bearer Keycloak-issued JWT, or a local/`wpat_` opaque token
  looked up via `auth_service.authenticate_access_token()`. This mirrors the
  logic in `main.py`'s `authz_middleware` (kept in sync manually — see that
  file's `_get_current_user_from_request` comment about why `/api/auth/me`
  needs its own fallback despite being outside the middleware).
- **Service tokens are the MCP server's auth mechanism** (`WAIP_TOKEN` in
  `mcp/`) — see `backend/README.md` and `docs/architecture/auth-and-rbac.md`. Created
  here via `POST /tokens`, admin-role-gated by an explicit `_require_admin()`
  check (not a route dependency) inside `get_current_user`'s resolution.
  `create_service_token`'s Keycloak-session and bearer-Keycloak branches both
  proxy through to a DB admin user row to satisfy `models.User`-typed
  downstream code — there's no real Keycloak-session concept of a service
  token issuer otherwise.
- **Refresh is single-use and rotating**: `POST /refresh` revokes the
  presented refresh token and issues a brand-new access+refresh pair every
  time — a replayed old refresh token fails.
- Cookie domain (`_cookie_domain()`) is derived from `OIDC_REDIRECT_URI`'s
  host so session cookies work across sibling subdomains (e.g.
  `weaverai.io` / `api-weaverai.io`) when the callback lands on a different
  host than the SPA.

## Services

- `auth_service.py` — password hashing/verification, JWT/session creation and validation, PKCE/state helpers, Keycloak token exchange, service-token generation/hashing.

## Auth / RBAC

This entire router is public at the middleware level (see the exemption list
above) — each route enforces its own requirements inline (e.g. `/tokens`
requires an authenticated caller via `get_current_user` plus an explicit admin
check; `/me` requires *some* valid credential but returns 401 rather than
falling through).
