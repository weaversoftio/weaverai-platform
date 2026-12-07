/** Client-side Kubernetes-safe slug, matching backend validate_gallery_model_name. */

const NAME_RE = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/
const FORBIDDEN = ['..', '/', '\\']
const RESERVED = new Set(['.imports', 'imports'])
const SHELL_META = /[;&|`$<>(){}[\]!#*?~]/

export const GALLERY_NAME_HINT =
  'Use lowercase letters, numbers, and hyphens only. Example: qwen-32b'

export function validateGalleryK8sName(
  raw: string,
  label = 'Name',
): string | null {
  const value = (raw || '').trim()
  if (!value) return `${label} is required`
  if (value.length > 63) return `${label} must be at most 63 characters`
  for (const bad of FORBIDDEN) {
    if (value.includes(bad)) return `${label} must not contain '${bad}'`
  }
  if ([...value].some((ch) => /\s/.test(ch) || ch.charCodeAt(0) < 32)) {
    return `${label} must not contain whitespace or control characters`
  }
  if (SHELL_META.test(value)) return `${label} contains unsupported characters`
  if (value.startsWith('.') || value.endsWith('.')) {
    return `${label} must not start or end with a dot`
  }
  const lower = value.toLowerCase()
  if (RESERVED.has(lower)) return `${label} is reserved`
  if (!NAME_RE.test(lower)) {
    return `${label} must be lowercase letters, numbers, and hyphens only (Kubernetes-safe slug)`
  }
  return null
}
