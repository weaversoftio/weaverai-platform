const ACCESS_TOKEN_KEY = 'weaverai_access_token'
const REFRESH_TOKEN_KEY = 'weaverai_refresh_token'
const ACCESS_EXPIRY_KEY = 'weaverai_access_expiry'

export function getAccessToken(): string | null {
  // Access token is kept in sessionStorage to reduce persistence risk.
  return sessionStorage.getItem(ACCESS_TOKEN_KEY)
}

export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_TOKEN_KEY)
}

// Epoch seconds at which the access token expires (0 if unknown).
export function getAccessTokenExpiry(): number {
  const v = sessionStorage.getItem(ACCESS_EXPIRY_KEY)
  return v ? Number(v) : 0
}

export interface SetTokensArgs {
  accessToken?: string
  refreshToken?: string
  expiresInSeconds?: number | null
}

export function setTokens({
  accessToken,
  refreshToken,
  expiresInSeconds,
}: SetTokensArgs): void {
  if (accessToken) sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken)
  if (refreshToken) localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken)
  if (expiresInSeconds != null) {
    const expiry = Math.floor(Date.now() / 1000) + Number(expiresInSeconds)
    sessionStorage.setItem(ACCESS_EXPIRY_KEY, String(expiry))
  }
}

export function clearTokens(): void {
  sessionStorage.removeItem(ACCESS_TOKEN_KEY)
  sessionStorage.removeItem(ACCESS_EXPIRY_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)
}
