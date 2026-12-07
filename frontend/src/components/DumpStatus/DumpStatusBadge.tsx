import './DumpStatus.css'

/**
 * Status pill for a backup / dump / restore row. Extracted from the identical
 * local copies in `pages/Backups/Overview.tsx`, `pages/Backups/Dumps.tsx` and
 * `components/DumpRestoreModal`. Styling comes from `.bk-badge` +
 * `.bk-status-*` in `pages/Backups/Backups.css`.
 */
export function DumpStatusBadge({
  status,
}: {
  status?: string | null
}): JSX.Element {
  const s = (status || 'unknown').toLowerCase()
  let cls = 'bk-status-pending'
  if (s === 'completed') cls = 'bk-status-ok'
  else if (s === 'failed') cls = 'bk-status-fail'
  else if (s === 'partial') cls = 'bk-status-partial'
  else if (s === 'running') cls = 'bk-status-running'
  return <span className={`bk-badge ${cls}`}>{status || 'unknown'}</span>
}

export default DumpStatusBadge
