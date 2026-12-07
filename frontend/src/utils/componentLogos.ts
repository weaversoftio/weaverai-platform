/**
 * Returns the logo URL for a component, derived from the logo path in component
 * data (from pipeline.yaml or generated). Returns null when there is no logo.
 */
export const getComponentLogo = (
  componentName: string | null | undefined,
  logoPath: string | null | undefined,
  componentType: 'common-bs' | 'databases-catalog' = 'common-bs',
): string | null => {
  if (!componentName || !logoPath) return null

  // If it's already a full URL, return it.
  if (logoPath.startsWith('http://') || logoPath.startsWith('https://')) {
    return logoPath
  }

  // Build the API endpoint URL for the logo.
  const apiPrefix =
    componentType === 'databases-catalog'
      ? '/api/databases'
      : '/api/common-bs/components'

  return `${apiPrefix}/${encodeURIComponent(componentName)}/logo`
}
