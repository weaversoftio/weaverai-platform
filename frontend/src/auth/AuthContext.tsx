import {
  createContext,
  useContext,
  useState,
  useEffect,
  useMemo,
  useCallback,
  type ReactNode,
} from 'react'
import {
  UserManager,
  WebStorageStateStore,
  type User as OidcUser,
} from 'oidc-client-ts'
import { setGetAccessToken, setOnAuthExpired } from '../services/api'
import {
  getAccessToken,
  getRefreshToken,
  getAccessTokenExpiry,
  clearTokens,
} from '../services/authTokens'
import {
  refreshAccessToken,
  isAuthRejection,
  getMe,
  logout as apiLogout,
} from '../services/authApi'
import type { AuthConfig, AuthUser } from '@/types/domain'
import { ROLE_STORAGE_KEY, type PlatformRole } from './roles'

function oidcPostLogoutRedirectUri(): string {
  return window.location.origin
}

export interface AuthContextValue {
  user: AuthUser | null
  loading: boolean
  login: () => void | Promise<void>
  logout: () => void | Promise<void>
  handleAuth: (info?: { user?: AuthUser | null; role?: string }) => void
  /** Session role (see `./roles`); null when signed out. */
  role: PlatformRole | string | null
  isAdmin: boolean
  /** Read-only non-admin. */
  isViewer: boolean
  authEnabled: boolean
}

const AuthContext = createContext<AuthContextValue | null>(null)

let _userManager: UserManager | null = null

export function getUserManager(): UserManager | null {
  return _userManager
}

// Pick the auth implementation: Keycloak OIDC when configured, otherwise the
// built-in username/password (local) flow against /api/auth/*.
export function AuthProvider({
  children,
  authConfig,
}: {
  children: ReactNode
  authConfig?: AuthConfig | null
}) {
  if (authConfig?.auth_enabled) {
    return (
      <OidcAuthProvider authConfig={authConfig}>{children}</OidcAuthProvider>
    )
  }
  return <LocalAuthProvider>{children}</LocalAuthProvider>
}

// ---------------------------------------------------------------------------
// Keycloak OIDC
// ---------------------------------------------------------------------------
function createUserManager(config: AuthConfig): UserManager {
  _userManager = new UserManager({
    authority: `${config.keycloak_url}/realms/${config.realm}`,
    client_id: config.client_id ?? '',
    redirect_uri: `${window.location.origin}/auth/callback`,
    post_logout_redirect_uri: oidcPostLogoutRedirectUri(),
    response_type: 'code',
    scope: 'openid profile email',
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: true,
    silent_redirect_uri: `${window.location.origin}/auth/silent-callback`,
  })
  return _userManager
}

function OidcAuthProvider({
  children,
  authConfig,
}: {
  children: ReactNode
  authConfig: AuthConfig
}) {
  const [user, setUser] = useState<AuthUser | null>(null)
  const [loading, setLoading] = useState(true)

  // Create UserManager + wire token getter SYNCHRONOUSLY during render.
  // useMemo runs during render (before any child effects), so _userManager and
  // _getAccessToken are populated before AuthCallback/SilentCallback effects fire.
  const userManager = useMemo(() => {
    const mgr = createUserManager(authConfig)
    setGetAccessToken(async () => {
      const u = await mgr.getUser()
      if (!u || u.expired) {
        try {
          const refreshed = await mgr.signinSilent()
          return refreshed?.access_token ?? null
        } catch {
          return null
        }
      }
      return u.access_token
    })
    return mgr
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authConfig?.keycloak_url, authConfig?.realm, authConfig?.client_id])

  useEffect(() => {
    if (!userManager) {
      setLoading(false)
      return
    }

    userManager
      .getUser()
      .then((u) => {
        setUser(u as AuthUser | null)
        setLoading(false)
      })
      .catch(() => setLoading(false))

    const handleUserLoaded = (u: OidcUser) => setUser(u as unknown as AuthUser)
    const handleUserUnloaded = () => setUser(null)
    const handleSilentRenewError = (err: unknown) =>
      console.error('Silent renew error:', err)

    userManager.events.addUserLoaded(handleUserLoaded)
    userManager.events.addUserUnloaded(handleUserUnloaded)
    userManager.events.addSilentRenewError(handleSilentRenewError)

    return () => {
      userManager.events.removeUserLoaded(handleUserLoaded)
      userManager.events.removeUserUnloaded(handleUserUnloaded)
      userManager.events.removeSilentRenewError(handleSilentRenewError)
      // NOTE: do NOT setGetAccessToken(null) here. The getter is wired in the
      // useMemo above (during render), not in this effect. Under React 18
      // StrictMode the effect runs setup→cleanup→setup; nulling it in cleanup
      // leaves _getAccessToken null (useMemo doesn't re-run), so every
      // authenticated API call goes out tokenless → 401.
    }
  }, [userManager])

  const isAdmin =
    user?.profile?.realm_access?.roles?.includes('weaverai-admin') ?? false
  const role: PlatformRole | null = user ? (isAdmin ? 'admin' : 'viewer') : null

  // Bridge the OIDC session into the storage keys that new_installer (JWT-era)
  // components still read directly — getAccessToken() (sessionStorage) and the
  // 'weaverai_role' flag (localStorage) — so they keep working under OIDC auth.
  useEffect(() => {
    if (user && !user.expired) {
      try {
        sessionStorage.setItem('weaverai_access_token', user.access_token || '')
      } catch {
        /* ignore */
      }
      try {
        localStorage.setItem(ROLE_STORAGE_KEY, role ?? 'viewer')
      } catch {
        /* ignore */
      }
    } else {
      try {
        sessionStorage.removeItem('weaverai_access_token')
      } catch {
        /* ignore */
      }
      try {
        localStorage.removeItem(ROLE_STORAGE_KEY)
      } catch {
        /* ignore */
      }
    }
  }, [user, role])

  const login = () => userManager?.signinRedirect()
  // Full RP-initiated logout. We build the end_session URL explicitly instead of
  // relying on signoutRedirect(): after a silent renew the stored user can lose
  // its id_token, so signoutRedirect() omits id_token_hint and Keycloak bounces
  // back WITHOUT killing the SSO session — ProtectedRoute then silently re-logs
  // you in. Passing id_token_hint (when present) AND client_id guarantees
  // Keycloak can identify and terminate the session.
  const logout = async () => {
    const afterLogout = oidcPostLogoutRedirectUri()
    if (!userManager) {
      window.location.href = afterLogout
      return
    }
    try {
      userManager.stopSilentRenew?.() // don't let renew resurrect the user mid-logout
      const u = await userManager.getUser()
      await userManager.removeUser() // clear local session first
      const endSession =
        await userManager.metadataService.getEndSessionEndpoint()
      if (!endSession) {
        window.location.href = afterLogout
        return
      }
      const params = new URLSearchParams({
        post_logout_redirect_uri: afterLogout,
        client_id: authConfig.client_id ?? '',
      })
      if (u?.id_token) params.set('id_token_hint', u.id_token)
      window.location.href = `${endSession}?${params.toString()}`
    } catch (e) {
      console.error('logout failed, clearing local session:', e)
      try {
        await userManager.removeUser()
      } catch {
        /* ignore */
      }
      window.location.href = afterLogout
    }
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        logout,
        handleAuth: () => {},
        role,
        isAdmin,
        isViewer: !isAdmin,
        authEnabled: true,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

// ---------------------------------------------------------------------------
// Built-in username/password (local) auth — backend /api/auth/*
// ---------------------------------------------------------------------------
function LocalAuthProvider({ children }: { children: ReactNode }) {
  _userManager = null
  const [user, setUser] = useState<AuthUser | null>(null)
  const [role, setRole] = useState<string | null>(() => {
    try {
      return localStorage.getItem('weaverai_role')
    } catch {
      return null
    }
  })
  const [loading, setLoading] = useState(true)

  // Wire the token getter SYNCHRONOUSLY during render (before child effects).
  // Returns the stored access token, refreshing proactively when it's near
  // expiry so authenticated requests rarely see a 401.
  useMemo(() => {
    setGetAccessToken(async () => {
      const cur = getAccessToken()
      const exp = getAccessTokenExpiry()
      const now = Math.floor(Date.now() / 1000)
      if (cur && (!exp || now < exp - 30)) return cur
      if (!getRefreshToken()) return cur || null
      try {
        await refreshAccessToken()
        return getAccessToken()
      } catch {
        return cur || null
      }
    })
    return null
  }, [])

  const applyAuth = useCallback(
    (info?: { user?: AuthUser | null; role?: string }) => {
      const r = info?.role || 'admin'
      setUser(info?.user || { username: 'admin' })
      setRole(r)
      try {
        localStorage.setItem('weaverai_role', r)
      } catch {
        /* ignore */
      }
    },
    [],
  )

  const clearAuth = useCallback(() => {
    clearTokens()
    try {
      localStorage.removeItem('weaverai_role')
    } catch {
      /* ignore */
    }
    setUser(null)
    setRole(null)
  }, [])

  // A request that stays 401 after a refresh attempt means the session is dead.
  useEffect(() => {
    setOnAuthExpired(() => clearAuth())
    return () => setOnAuthExpired(() => {})
  }, [clearAuth])

  // Restore an existing session on load (refresh token survives in localStorage
  // across tab closes; access token in sessionStorage does not). Always try
  // getMe() even with no local tokens: it also picks up a waip_session cookie
  // left by a completed backend-brokered SSO login (LoginPage's SSO button).
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const me = await getMe()
        if (!cancelled)
          applyAuth({ user: me?.user as AuthUser, role: me?.role })
      } catch {
        try {
          await refreshAccessToken()
          const me = await getMe()
          if (!cancelled)
            applyAuth({ user: me?.user as AuthUser, role: me?.role })
        } catch (err) {
          if (cancelled) return
          if (isAuthRejection(err)) {
            clearAuth()
          } else {
            // Backend unreachable/5xx: keep the saved refresh token so the
            // next load can restore the session once the backend is back.
            setUser(null)
            setRole(null)
          }
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [applyAuth, clearAuth])

  const logout = useCallback(async () => {
    let leaving = false
    try {
      leaving = await apiLogout(oidcPostLogoutRedirectUri())
    } catch {
      /* ignore */
    }
    // The browser is already heading to Keycloak's end-session URL, which returns to the
    // post-logout URI. Clearing state here would route to /login, whose SSO auto-redirect
    // would win the race and land the user on the Keycloak sign-in form.
    if (leaving) return
    clearAuth()
  }, [clearAuth])

  const isAdmin = (role || 'admin') === 'admin'

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login: () => {},
        logout,
        handleAuth: applyAuth,
        role,
        isAdmin,
        isViewer: !isAdmin,
        authEnabled: false,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
