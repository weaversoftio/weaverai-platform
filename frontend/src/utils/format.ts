/**
 * Small display formatters shared across pages and components.
 *
 * Both of these existed as private copies (`pages/Backups/Dumps.tsx`,
 * `pages/Backups/AppConfigs.jsx`, `pages/Services/ServiceAppPage.tsx`); they
 * live here so a fourth copy never appears.
 */

/** Human byte size, `—` for 0/null (a dump row with no size yet). */
export function fmtBytes(n?: number | null): string {
  if (!n) return '—'
  const u = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let v = n
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v.toFixed(1)} ${u[i]}`
}

/**
 * Modifier class for a pod phase, to be used together with `.pod-status-dot`
 * (defined in `pages/Services/Services.css`):
 *
 *   <span className={`pod-status-dot ${podStatusClass(pod.status)}`} />
 */
export function podStatusClass(phase?: string | null): string {
  const p = (phase || '').toLowerCase()
  if (p === 'running') return 'pod-status-running'
  if (p === 'pending') return 'pod-status-pending'
  if (p === 'failed' || p === 'error') return 'pod-status-failed'
  if (p === 'succeeded') return 'pod-status-succeeded'
  return 'pod-status-unknown'
}
