// Stale-while-revalidate cache for sidebar data: render the last known value
// instantly, then refresh in the background. Best-effort; storage may be
// unavailable.
const PREFIX = 'waip_sidebar_cache:'

export const readSidebarCache = <T>(key: string, fallback: T): T => {
  try {
    const raw = localStorage.getItem(PREFIX + key)
    return raw === null ? fallback : (JSON.parse(raw) as T)
  } catch {
    return fallback
  }
}

export const writeSidebarCache = (key: string, value: unknown): void => {
  try {
    localStorage.setItem(PREFIX + key, JSON.stringify(value))
  } catch {
    /* ignore storage failures */
  }
}
