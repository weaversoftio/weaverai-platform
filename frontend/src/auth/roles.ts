/**
 * Platform session roles, as resolved by the backend (`/api/auth/me` → `role`)
 * and mirrored into localStorage['weaverai_role'] by AuthContext.
 *
 * - `admin`  — full access.
 * - `viewer` — read-only.
 */
export type PlatformRole = 'admin' | 'viewer'

export const ROLE_STORAGE_KEY = 'weaverai_role'

/** The legacy localStorage role flag (null when unset or storage is blocked). */
export function getStoredRole(): string | null {
  try {
    return localStorage.getItem(ROLE_STORAGE_KEY)
  } catch {
    return null
  }
}

/** True for roles that get viewer-level (read-only) UI on platform resources. */
export function isReadOnlyRole(role: string | null | undefined): boolean {
  return role === 'viewer'
}
