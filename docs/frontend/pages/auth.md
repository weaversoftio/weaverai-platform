# Auth pages

Two parallel auth modes, picked at runtime by `AuthProvider` based on `GET /api/auth/config`'s `auth_enabled`: **Keycloak OIDC** (`OidcAuthProvider`) when enabled, otherwise the built-in **local username/password** flow (`LocalAuthProvider`) against `/api/auth/*`. `frontend/src/auth/AuthContext.tsx` holds both implementations behind one `useAuth()` interface (`user`, `loading`, `login`, `logout`, `isAdmin`, `isViewer`, `authEnabled`).

## Routes

| Path | Component | Purpose |
|---|---|---|
| `/auth/callback` | `AuthCallback` (`auth/AuthCallback.tsx`) | OIDC redirect landing page — completes `signinRedirectCallback()`, then hard-redirects to `postLoginPath()` (`/v2/` or `/cluster/overview`); its error-state "Return to home" button goes to `/`. Rendered **outside** `ProtectedRoute`/`Layout` since auth isn't resolved yet |
| `/auth/silent-callback` | `SilentCallback` (`auth/SilentCallback.tsx`) | Iframe target for OIDC's silent token renewal (`signinSilentCallback()`); renders nothing |
| `/login` | `LoginRoute` (`auth/LoginRoute.tsx`) | `ProtectedRoute` wrapper that full-page-navigates a signed-in user to `postLoginPath()` |
| *(no route — rendered by `ProtectedRoute`)* | `LoginPage` (`pages/Auth/LoginPage.tsx`) | Local-mode login form; only ever shown when `!authEnabled && !user` |

`LoginPage` is still not a component route of its own — `ProtectedRoute` renders it in place of the app when local auth has no session. A dedicated `/login` URL now exists: `LoginRoute` (`auth/LoginRoute.tsx`, registered in `App.tsx`) wraps `ProtectedRoute`, so signed out it shows `LoginPage` (local) or redirects to Keycloak (SSO), and signed in it sends the user to `postLoginPath()`.

## Code map

| | |
|---|---|
| Page dir | `frontend/src/pages/Auth/` + `frontend/src/auth/` (`AuthContext`, `ProtectedRoute`, `AuthCallback`, `SilentCallback`) |
| Backend router | `auth.py` (`/api/auth/*`) |
| MCP tool file | `mcp/src/waip_mcp/tools/auth.py`, `service_tokens.py` |

## Key UI flows

- **Gate**: `ProtectedRoute` wraps every routed page. While `loading` it shows a spinner; in OIDC mode with no user it triggers `signinRedirect()` (with a retry UI if the redirect itself throws); in local mode with no user it renders `LoginPage` inline instead of redirecting anywhere.
- **Local login**: `LoginPage` posts to `login(username, password)` (`services/authApi.ts`), which stores tokens via `setTokens` (access token → `sessionStorage`, refresh token → `localStorage`, both under `weaverai_*` keys) and calls back into `AuthContext.handleAuth`. If the backend also has SSO configured, the page offers a "Sign in with SSO" button (`startSsoLogin`) alongside the local form; that button returns through `/login` so `LoginRoute` resolves the session and continues to `postLoginPath()`.
- **Token refresh**: the local-mode token getter (wired into `services/api/client.ts`'s interceptor) proactively refreshes when the access token is within 30s of expiry, and the API client's 401 response interceptor triggers one more refresh-and-retry before giving up and calling `onAuthExpired` to clear the session.
- **OIDC session bridge**: even under OIDC, `AuthContext` mirrors the access token into `sessionStorage` and the resolved role (`weaverai-admin` realm role → `admin`/`viewer`) into `localStorage['weaverai_role']`, so components that still read those keys directly (a holdover from the pre-OIDC JWT-only era) keep working unchanged.
- **Logout**: OIDC logout builds an explicit Keycloak `end_session` URL (with `id_token_hint` when available) rather than relying on `signoutRedirect()`, because a silently-renewed session can lose its `id_token` and cause an incomplete SSO logout; local logout calls `/api/auth/logout` then clears local tokens regardless of the response. OIDC logout lands on `window.location.origin` (`/`).

No feature-flag dependency (auth mode is driven by `auth_enabled` from `/api/auth/config`, a separate config endpoint from the `FeaturesContext`/`/api/config` feature flags).
