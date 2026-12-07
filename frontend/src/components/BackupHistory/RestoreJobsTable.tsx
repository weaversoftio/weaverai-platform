import { DumpStatusBadge } from '@/components/DumpStatus/DumpStatusBadge'
import { DumpErrorDetails } from '@/components/DumpStatus/DumpErrorDetails'
import type {
  DatabaseDumpRestore,
  RestoreJob,
  UnifiedRestoreRow,
} from '@/types/domain'

const KIND_LABEL: Record<UnifiedRestoreRow['kind'], string> = {
  app_backup: 'App Backup',
  db_dump: 'Database Dump',
}

/** Normalize a Velero `RestoreJob` into the shared row shape. */
export const restoreRowFromAppRestore = (r: RestoreJob): UnifiedRestoreRow => ({
  kind: 'app_backup',
  id: r.id,
  name: r.source_backup_name,
  subtype: r.mode ?? null,
  status: r.status,
  timestamp: r.created_at ?? null,
  source: r,
})

/** Normalize a `DatabaseDumpRestore` into the shared row shape. */
export const restoreRowFromDumpRestore = (
  r: DatabaseDumpRestore,
): UnifiedRestoreRow => ({
  kind: 'db_dump',
  id: r.id,
  name: r.db_name,
  subtype: r.method ?? 'db',
  engine: r.engine,
  status: r.status,
  logs: r.logs,
  timestamp: r.created_at ?? null,
  source: r,
})

interface RestoreJobsTableProps {
  rows: UnifiedRestoreRow[]
}

/** Merged "Restore jobs" table for both App Backup and Database Dump restores. */
const RestoreJobsTable = ({ rows }: RestoreJobsTableProps) => {
  if (rows.length === 0) return null

  const sorted = [...rows].sort((a, b) =>
    (b.timestamp || '').localeCompare(a.timestamp || ''),
  )

  return (
    <div className="bk-panel">
      <h2 className="bk-h2">Restore jobs</h2>
      <table className="bk-table">
        <thead>
          <tr>
            <th>Source</th>
            <th>Type</th>
            <th>Mode / Engine</th>
            <th>Status</th>
            <th>Created</th>
            <th>Logs</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => (
            <tr key={`${row.kind}-${row.id}`}>
              <td>{row.name}</td>
              <td>{KIND_LABEL[row.kind]}</td>
              <td>
                {row.subtype}
                {row.engine ? ` (${row.engine})` : ''}
              </td>
              <td>
                <DumpStatusBadge status={row.status} />
              </td>
              <td>
                {row.timestamp ? new Date(row.timestamp).toLocaleString() : '—'}
              </td>
              <td>
                {row.kind === 'db_dump' && (
                  <DumpErrorDetails error={row.logs} label="log" />
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default RestoreJobsTable
