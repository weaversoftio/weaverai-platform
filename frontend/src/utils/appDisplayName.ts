/** Card / sidebar title for a catalog app: its display name, else its id. */
export function appDisplayName(
  name: string | undefined,
  appName: string | undefined | null,
): string {
  return (appName || name || '').trim() || 'App'
}

/** Trimmed catalog description ('' when missing). */
export function appDescription(description: string | undefined | null): string {
  return (description || '').trim()
}
