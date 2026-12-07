export const V2_BASE = '/v2'
/** Where the classic (v1) UI starts. */
export const V1_HOME = '/cluster/overview'
const UI_BASE_KEY = 'weaverai_ui_base'

/** Router basename for the current URL: '/v2' for the v2 UI, '' for v1. */
export function getUiBase(pathname: string = window.location.pathname): string {
  return pathname === V2_BASE || pathname.startsWith(`${V2_BASE}/`)
    ? V2_BASE
    : ''
}

/**
 * Remember which UI the user was on so the OAuth callback (registered at the
 * root, outside /v2) can send them back. Call on every non-auth page load.
 */
export function rememberUiBase(
  pathname: string = window.location.pathname,
): void {
  if (
    pathname.startsWith('/auth/') ||
    pathname === '/login' ||
    pathname === '/'
  )
    return
  try {
    sessionStorage.setItem(UI_BASE_KEY, getUiBase(pathname))
  } catch {
    /* storage unavailable: fall back to v1 */
  }
}

/** Where to land after sign-in: '/v2/' or V1_HOME. */
export function postLoginPath(): string {
  try {
    const saved = sessionStorage.getItem(UI_BASE_KEY)
    if (saved === null) return preferredUi() === 'v2' ? `${V2_BASE}/` : V1_HOME
    return saved === V2_BASE ? `${V2_BASE}/` : V1_HOME
  } catch {
    return preferredUi() === 'v2' ? `${V2_BASE}/` : V1_HOME
  }
}

export type UiVersion = 'v1' | 'v2'

/** Current UI for a pathname. */
export function currentUiVersion(
  pathname: string = window.location.pathname,
): UiVersion {
  return getUiBase(pathname) === V2_BASE ? 'v2' : 'v1'
}

/**
 * Same page in the other UI. The router basename is fixed at load, so callers
 * navigate with a full page load to this URL.
 */
export function uiSwitchPath(
  target: UiVersion,
  pathname: string,
  search = '',
  hash = '',
): string {
  const inV2 = getUiBase(pathname) === V2_BASE
  const rest = inV2 ? pathname.slice(V2_BASE.length) || '/' : pathname
  if (target === 'v2') return `${V2_BASE}${rest}${search}${hash}`
  const v1Path = rest === '/' ? V1_HOME : rest
  return `${v1Path}${search}${hash}`
}

const UI_PREF_KEY = 'weaverai_ui_pref'

/** The UI the user picked with the V1/V2 switch. v2 until they pick v1. */
export function preferredUi(): UiVersion {
  try {
    return localStorage.getItem(UI_PREF_KEY) === 'v1' ? 'v1' : 'v2'
  } catch {
    return 'v2'
  }
}

export function setPreferredUi(version: UiVersion): void {
  try {
    localStorage.setItem(UI_PREF_KEY, version)
  } catch {
    /* storage unavailable: the choice just won't stick */
  }
}

/**
 * Where to send a page load so it lands on the preferred UI: v2 by default,
 * v1 only for people who chose it. null = stay put (already on the right UI,
 * /login, or an OAuth callback).
 */
export function defaultUiRedirect(
  pathname: string,
  search = '',
  hash = '',
): string | null {
  if (pathname.startsWith('/auth/') || pathname === '/login') return null
  if (getUiBase(pathname) === V2_BASE) return null
  if (preferredUi() === 'v1') return null
  return uiSwitchPath('v2', pathname, search, hash)
}
