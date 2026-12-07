import axios, { type AxiosRequestConfig } from 'axios'

import {
  getAccessToken,
  getRefreshToken,
  setTokens,
  clearTokens,
} from './authTokens'
import type { AuthConfig, AuthUser } from '@/types/domain'

/** `/api/auth/me` returns the user nested alongside its resolved role. */
export interface MeResponse {
  user?: AuthUser
  role?: string
  [key: string]: unknown
}

const API_BASE_URL = import.meta.env.VITE_API_URL || ''

const authApi = axios.create({
  baseURL: API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  timeout: 60000,
  withCredentials: true,
})

interface TokenResponse {
  access_token: string
  refresh_token?: string
  expires_in_seconds?: number
  [key: string]: unknown
}

export async function getAuthConfig(): Promise<AuthConfig> {
  const res = await authApi.get('/api/auth/config')
  return res.data
}

export async function login(
  username: string,
  password: string,
): Promise<TokenResponse> {
  const res = await authApi.post('/api/auth/login', { username, password })
  setTokens({
    accessToken: res.data.access_token,
    refreshToken: res.data.refresh_token,
    expiresInSeconds: res.data.expires_in_seconds,
  })
  return res.data
}

// Refresh tokens are single-use/rotating on the backend: two concurrent callers
// (e.g. React 18 StrictMode double-invoking an effect) racing this with the same
// refresh token would have the loser 401 and wipe out the winner's fresh tokens.
// Share one in-flight request across concurrent callers to avoid that race.
let _refreshPromise: Promise<TokenResponse> | null = null

/**
 * True only when the server explicitly rejected the credentials (400/401/403).
 * Network errors and 5xx (e.g. a backend outage) are transient: callers must
 * not discard a saved session because of them.
 */
export function isAuthRejection(err: unknown): boolean {
  if (!axios.isAxiosError(err)) return false
  const status = err.response?.status
  return status === 400 || status === 401 || status === 403
}

export async function refreshAccessToken(): Promise<TokenResponse> {
  if (_refreshPromise) return _refreshPromise

  const refreshToken = getRefreshToken()
  if (!refreshToken) {
    throw new Error('No refresh token')
  }

  _refreshPromise = authApi
    .post('/api/auth/refresh', { refresh_token: refreshToken })
    .then((res) => {
      setTokens({
        accessToken: res.data.access_token,
        refreshToken: res.data.refresh_token,
        expiresInSeconds: res.data.expires_in_seconds,
      })
      return res.data
    })
    .finally(() => {
      _refreshPromise = null
    })

  return _refreshPromise
}

/** Resolves true when the browser is being sent to Keycloak's end-session URL. */
export async function logout(postLogoutRedirectUri?: string): Promise<boolean> {
  const refreshToken = getRefreshToken()
  const accessToken = getAccessToken()

  try {
    const res = await authApi.post(
      '/api/auth/logout',
      {
        refresh_token: refreshToken || undefined,
        post_logout_redirect_uri: postLogoutRedirectUri,
      },
      accessToken
        ? { headers: { Authorization: `Bearer ${accessToken}` } }
        : undefined,
    )
    if (res.data?.logout_url) {
      clearTokens()
      window.location.href = res.data.logout_url
      return true
    }
  } catch {
    // Ignore network/auth errors on logout.
  } finally {
    clearTokens()
  }
  return false
}

export async function getMe(): Promise<MeResponse> {
  const accessToken = getAccessToken()
  const config: AxiosRequestConfig = { withCredentials: true }
  if (accessToken) {
    config.headers = { Authorization: `Bearer ${accessToken}` }
  }

  const res = await authApi.get('/api/auth/me', config)
  return res.data
}

export function startSsoLogin(returnTo?: string, idpHint?: string): void {
  const path = returnTo || window.location.pathname || '/'
  const base = API_BASE_URL || ''
  const params = new URLSearchParams({ return_to: path })
  if (idpHint) params.set('idp_hint', idpHint)
  window.location.href = `${base}/api/auth/oidc/start?${params.toString()}`
}
