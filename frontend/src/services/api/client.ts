import axios, { type AxiosError, type InternalAxiosRequestConfig } from 'axios'

import { getAccessToken } from '../authTokens'
import type { InstallOptions } from '@/types/domain'

// Use relative URLs to leverage the Vite proxy in Docker, or a direct URL for local dev.
export const API_BASE_URL = import.meta.env.VITE_API_URL || ''

export const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 600000, // 10 minutes timeout for long-running installations
  withCredentials: true,
})

/** Re-exported so SSE/download helpers can build URLs with the current token. */
export { getAccessToken }

type TokenGetter = () => Promise<string | null>

// Auth token injection — set by AuthContext to avoid circular imports.
let _getAccessToken: TokenGetter | null = null
export function setGetAccessToken(fn: TokenGetter): void {
  _getAccessToken = fn
}

// Invoked when a request stays 401 after a refresh attempt (session truly dead).
// AuthContext registers this to drop the user back to the login screen.
let _onAuthExpired: (() => void) | null = null
export function setOnAuthExpired(fn: () => void): void {
  _onAuthExpired = fn
}

// Request interceptor: inject Bearer token.
api.interceptors.request.use(async (config) => {
  if (_getAccessToken) {
    const token = await _getAccessToken()
    if (token) {
      config.headers['Authorization'] = `Bearer ${token}`
    }
  }
  return config
})

// Response interceptor: on 401 try a silent refresh once (serialized across
// concurrent requests).
type RetriableConfig = InternalAxiosRequestConfig & { _retried?: boolean }
let _refreshPromise: Promise<string | null> | null = null

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as RetriableConfig | undefined
    if (
      error.response?.status === 401 &&
      originalRequest &&
      !originalRequest._retried &&
      _getAccessToken
    ) {
      originalRequest._retried = true
      try {
        if (!_refreshPromise) {
          _refreshPromise = _getAccessToken().finally(() => {
            _refreshPromise = null
          })
        }
        const token = await _refreshPromise
        if (token) {
          originalRequest.headers['Authorization'] = `Bearer ${token}`
          return api(originalRequest)
        }
      } catch {
        // Refresh failed — let the 401 propagate.
      }
    }
    // 401 that survived a refresh attempt (or had no token to begin with):
    // the session is dead — notify AuthContext to force re-login.
    if (error.response?.status === 401 && originalRequest?._retried) {
      _onAuthExpired?.()
    }
    return Promise.reject(error)
  },
)

/** Maps install options to request body; prefers main_ui_route, accepts legacy ui_httproute_name. */
export function applyMainUiRouteOption(
  body: Record<string, unknown>,
  options: InstallOptions = {},
): void {
  const u = options.main_ui_route ?? options.ui_httproute_name
  if (u != null && String(u).trim() !== '') {
    body.main_ui_route = String(u).trim()
  }
}

/** In-place reinstall: same install pipeline as helm upgrade --install (no uninstall). */
export function applyReinstallUpgradeOption(
  body: Record<string, unknown>,
  options: InstallOptions = {},
): void {
  if (options.reinstall_upgrade === true) {
    body.reinstall_upgrade = true
  }
}
