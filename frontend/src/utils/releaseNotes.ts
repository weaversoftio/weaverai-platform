// Shared helpers for the "What's New" / release-notes seen-state.
export const RELEASE_NOTES_SEEN_KEY = 'waip_last_seen_version'

export const getLastSeenVersion = (): string | null => {
  try {
    return localStorage.getItem(RELEASE_NOTES_SEEN_KEY)
  } catch {
    return null
  }
}

export const markVersionSeen = (version: string | null | undefined): void => {
  if (!version) return
  try {
    localStorage.setItem(RELEASE_NOTES_SEEN_KEY, version)
  } catch {
    /* ignore storage failures */
  }
}

// Badge shows whenever the running version differs from what the user last saw
// (includes the first-ever visit, where lastSeen is null).
export const hasUnseenRelease = (
  platformVersion: string | null | undefined,
): boolean => !!platformVersion && getLastSeenVersion() !== platformVersion

// Auto-popup only on a real bump — not on the first-ever visit (no stored value).
export const shouldAutoShowWhatsNew = (
  platformVersion: string | null | undefined,
): boolean => {
  const lastSeen = getLastSeenVersion()
  return !!platformVersion && !!lastSeen && lastSeen !== platformVersion
}
