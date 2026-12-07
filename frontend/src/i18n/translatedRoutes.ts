/**
 * Route prefixes whose PAGE content is translated. The shell (sidebar, top bar)
 * is always translated; <main> stays en/ltr for every route not listed here.
 * Each stage appends its routes (paths as seen by the router, without the /v2 base).
 */
export const TRANSLATED_ROUTE_PREFIXES: readonly string[] = []

export function isTranslatedRoute(
  pathname: string,
  prefixes: readonly string[] = TRANSLATED_ROUTE_PREFIXES,
): boolean {
  const path = (pathname || '').replace(/\/$/, '') || '/'
  return prefixes.some((p) => path === p || path.startsWith(`${p}/`))
}
