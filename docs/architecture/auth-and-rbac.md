# Auth & RBAC

How WeaverAI Platform authenticates humans, agents, and service integrations, and how it decides what an authenticated caller is allowed to do.

## Code map

| Concern | File |
|---|---|
| RBAC middleware, conditional router registration | `backend/app/main.py` (`authz_middleware`) |
| Login/refresh/logout/OIDC/service-token endpoints | `backend/app/api/auth.py` |
| Session/token issuance, password hashing, Keycloak JWT validation via JWKS, token exchange | `backend/app/services/auth_service.py` |
| Feature flags for auth behavior | `backend/app/config.py` (`Settings`) |
| Frontend: pick OIDC vs local login | `frontend/src/auth/AuthContext.tsx` |
| Frontend: OIDC redirect callback | `frontend/src/auth/AuthCallback.tsx` |
| Frontend: token storage | `frontend/src/services/authTokens.ts` |
| Frontend: login/refresh/me API calls | `frontend/src/services/authApi.ts` |
| MCP: interactive login / whoami | `mcp/src/waip_mcp/tools/auth.py` |
| MCP: mint/list/revoke service tokens | `mcp/src/waip_mcp/tools/service_tokens.py` |
| Downstream-app SSO (OpenWebUI, LiteLLM, Langfuse) | `docs/oauth-sso-setup.md` |

## Two login modes

The platform supports two independent ways to authenticate a human user, selected per-instance:

1. **Keycloak / OIDC**, when `KEYCLOAK_ISSUER_URL` and `KEYCLOAK_CLIENT_SECRET` are both set (`auth_service.keycloak_enabled()`). The frontend redirects to Keycloak's authorization endpoint with PKCE (`GET /api/auth/oidc/start`), Keycloak calls back to `GET /api/auth/oidc/callback`, the backend exchanges the code for tokens, validates the resulting Keycloak access token, and creates a server-side `Session` row keyed by an opaque `waip_session` httponly cookie (`auth_service.create_session`). The session is refreshed transparently server-side (`refresh_session_if_needed`) using the stored Keycloak refresh token when its access token is within 60 seconds of expiring.
   **Keycloak email/password (no redirect)** — `POST /api/auth/password-login`, only when `KEYCLOAK_PASSWORD_LOGIN_ENABLED` is on and Keycloak is enabled (`/api/auth/config.password_login_enabled`). The backend runs the Resource Owner Password grant on `KEYCLOAK_CLIENT_ID` (client needs `directAccessGrantsEnabled`), then creates exactly the same session + `waip_session` cookie as the OIDC callback (shared `_create_session_from_tokens` in `api/auth.py`: same role extraction, `email_verified`). Outcomes: `200 {status: ok, role, username}`; `401 Invalid email or password` (wrong password, unknown user, or no password credential such as Google-only — identical, no enumeration); `403 This account is disabled`; `200 {status: password_change_required}` when Keycloak answers "Account is not fully set up" (correct temporary password, `UPDATE_PASSWORD` pending). Keycloak unreachable/misconfigured → `503`. Rate limit: 10 attempts per (username, client IP) per 5 minutes, in-memory **per uvicorn worker** → `429`. Passwords are never logged. Keycloak realm brute-force detection (if enabled on the realm) also counts ROPC failures.
2. **Local username/password**, always available unless `WEAVERAI_LOCAL_LOGIN_ENABLED` is set to `false`/`0`/`no` (`weaverai_local_login_enabled` in `Settings`, read via `auth_service.local_login_enabled()`). `POST /api/auth/login` verifies a PBKDF2-SHA256 hash (`weaverai_password_pbkdf2_iterations`, default 390000 iterations) and returns a pair of **opaque** bearer tokens — not JWTs — generated with `secrets.token_urlsafe`: an access token (`weaverai_access_ttl_seconds`, default 900s) and a refresh token (`weaverai_refresh_ttl_seconds`, default 86400s). Only their SHA-256 hashes are stored, in the `AccessToken`/`RefreshToken` tables. `POST /api/auth/refresh` rotates both tokens (the old refresh token is revoked on use).

When both are enabled, Keycloak takes precedence for `/api/auth/me` and the auth middleware, but local login keeps working (see `_get_current_user_from_request`'s explicit fallback to `authenticate_access_token` for non-`wpat_` bearer tokens, so a reload doesn't drop a locally-logged-in user to the login screen).

A local admin user is bootstrap-created on first startup from `WEAVERAI_ADMIN_USERNAME`/`WEAVERAI_ADMIN_PASSWORD` (both default to `admin`; `auth_service.py` refuses to bootstrap if the password is empty).

**Frontend storage** (`frontend/src/services/authTokens.ts`): the access token lives in `sessionStorage`, the refresh token in `localStorage`. `AuthContext.tsx` picks `OidcAuthProvider` (backed by `oidc-client-ts`, session storage state) or `LocalAuthProvider` at render time based on `GET /api/auth/config`'s `auth_enabled` flag.

## Service tokens (`wpat_...`)

Long-lived tokens for agents and automation (the MCP server's primary auth mechanism). Minted via `POST /api/auth/tokens` (admin-only — see `mcp/src/waip_mcp/tools/service_tokens.py`), with a name, a role (`admin`, `viewer`, or **`apppilot`**), and an optional expiry in days. Mintable roles are allowlisted to that set. The plaintext is returned exactly once; only its hash is stored (`ServiceToken.token_hash`). `SERVICE_TOKEN_PREFIX = "wpat_"` (`auth_service.py`) is how every token-consuming code path (the RBAC middleware, `authenticate_access_token`) distinguishes a service token from a local opaque access token — both are otherwise passed the same way, as `Authorization: Bearer <token>`. A service token resolves to the `User` who created it (or, failing that, any active user sharing its role) for auditing/ownership purposes.

**`apppilot` is a service-token-only role** (no Keycloak group, not assignable to human users via Management). It exists so the AppPilot MCP pod can call `/api/apppilot/*` without a full admin `wpat_`. Seed creates an active system user `svc-apppilot` (hidden from `GET /api/management/users`, not updateable/deletable) so token resolution has a proxy user. See `docs/backend/routers/apppilot.md` and `docs/catalog/apppilot.md`.

## RBAC enforcement

The single point of enforcement is `authz_middleware` in `backend/app/main.py`, registered as global Starlette middleware (so it runs before route handlers, including ones with their own `Depends`). Per request it:

1. Passes through unauthenticated: `/api/auth/*`, `/health`, `/`, `/api/config`, and CORS `OPTIONS` preflights.
2. Passes through everything when `Settings.authz_disabled()` is true — the `WEAVERAI_DISABLE_AUTHZ=1` dev/test bypass, read live from the environment on every call (not cached), so tests can flip it per-case.
3. Otherwise resolves an identity + role: Keycloak session cookie → Keycloak bearer JWT → `wpat_` service token → local opaque access token, in that order when Keycloak is enabled; local opaque token only, otherwise. No identity resolves → `401`.
4. Enforces role **deny-by-default**: `admin` gets full access. `viewer` is restricted to `GET`/`HEAD` and only on an explicit path-prefix allowlist (`/api/clusters`, `/api/components`, `/api/catalog`, `/api/databases`, `/api/common-bs/components`, `/api/gateway/components`, `/api/inference`, `/api/huggingface`, `/api/model-uploads`, `/api/installations`, `/api/gpu-operator`, `/api/mcp`, `/api/mcp-proxy`, `/api/release-notes`, `/api/skills`) — anything else, or any non-GET/HEAD verb, is `403`, with one exception: `POST /api/feedback` (exact method and path) is allowed for viewers so any signed-in user can send feedback; the list and status routes stay admin-only, checked in the router. `apppilot` may use any method but only when the path starts with `/api/apppilot`; otherwise `403`. Any other role name → `403`. Viewers still cannot reach `/api/apppilot` (it is not on the viewer allowlist). Newer routers such as `/api/assistant`, `/api/cluster-monitoring`, `/api/security-audit`, and `/api/n8n` remain admin-only for humans (each router's module docstring notes this, e.g. `assistant.py`, `dev_apps.py`).


Identity resolution and role enforcement go through `auth_service.py` exclusively; there is no second, route-level identity path.

## Key env vars / settings

| Setting (`backend/app/config.py`) | Env var | Default | Effect |
|---|---|---|---|
| `weaverai_local_login_enabled` | `WEAVERAI_LOCAL_LOGIN_ENABLED` | `true` | Local username/password login available alongside OIDC. |
| `weaverai_access_ttl_seconds` | `WEAVERAI_ACCESS_TTL_SECONDS` | `900` | Local opaque access token lifetime. |
| `weaverai_refresh_ttl_seconds` | `WEAVERAI_REFRESH_TTL_SECONDS` | `86400` | Local opaque refresh token lifetime. |
| `weaverai_password_pbkdf2_iterations` | `WEAVERAI_PASSWORD_PBKDF2_ITERATIONS` | `390000` | PBKDF2-SHA256 iteration count for local password hashing. |
| `weaverai_admin_username` / `weaverai_admin_password` | `WEAVERAI_ADMIN_USERNAME` / `WEAVERAI_ADMIN_PASSWORD` | `admin` / `admin` | Bootstrap local admin account, created once on first startup. |
| `session_ttl_seconds` | `SESSION_TTL_SECONDS` | `28800` (8h) | Keycloak session cookie (`waip_session`) lifetime. |
| n/a (`Settings.authz_disabled()`, not a pydantic field) | `WEAVERAI_DISABLE_AUTHZ` | unset (off) | Set to `1` to bypass `authz_middleware` entirely — dev/test only. |
| `keycloak_issuer_url` / `keycloak_client_secret` | `KEYCLOAK_ISSUER_URL` / `KEYCLOAK_CLIENT_SECRET` | empty | Both must be set for `auth_service.keycloak_enabled()` to be true. |
| `keycloak_password_login_enabled` | `KEYCLOAK_PASSWORD_LOGIN_ENABLED` | `false` | Enables `POST /api/auth/password-login` (Keycloak ROPC). Effective only with Keycloak enabled. |

## See also

- `docs/oauth-sso-setup.md` — Keycloak realm/client setup for downstream apps (OpenWebUI, LiteLLM, Langfuse); not WeaverAI Platform's own login, but the same Keycloak instance.
- `docs/architecture/feature-flags.md` — full flag table, including `WEAVERAI_LOCAL_LOGIN_ENABLED` and `WEAVERAI_DISABLE_AUTHZ`.
- `docs/architecture/overview.md` — where auth fits among the frontend/backend/MCP layers.
