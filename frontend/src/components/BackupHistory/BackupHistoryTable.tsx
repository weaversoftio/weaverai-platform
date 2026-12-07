import { useState } from 'react'
import { DumpStatusBadge } from '@/components/DumpStatus/DumpStatusBadge'
import { DumpErrorDetails } from '@/components/DumpStatus/DumpErrorDetails'
import { fmtBytes } from '@/utils/format'
import type { AppBackup, DatabaseDump, UnifiedBackupRow } from '@/types/domain'

const KIND_LABEL: Record<UnifiedBackupRow['kind'], string> = {
  app_backup: 'App Backup',
  db_dump: 'Database Dump',
}

/** Normalize an `AppBackup` into the shared row shape. */
export const rowFromAppBackup = (b: AppBackup): UnifiedBackupRow => ({
  kind: 'app_backup',
  id: b.id,
  name: b.app_name,
  subtype: b.mode ?? null,
  status: b.status,
  size_bytes: b.size_bytes,
  timestamp: (b.started_at as string) ?? b.created_at ?? null,
  is_imported: !!b.is_imported,
  source: b,
})

/** Normalize a `DatabaseDump` into the shared row shape. */
export const rowFromDatabaseDump = (d: DatabaseDump): UnifiedBackupRow => ({
  kind: 'db_dump',
  id: d.id,
  name: d.db_name,
  subtype: d.method ?? 'db',
  engine: d.engine,
  status: d.status,
  size_bytes: d.size_bytes,
  error: d.error,
  timestamp: d.started_at ?? d.created_at ?? null,
  is_imported: !!d.is_imported,
  source: d,
})

interface BackupHistoryTableProps {
  rows: UnifiedBackupRow[]
  s3Ready: boolean
  busy: string
  onDownload: (row: UnifiedBackupRow) => void
  onRestore: (row: UnifiedBackupRow) => void
  onDelete: (row: UnifiedBackupRow) => void
  onDiagnose: (row: UnifiedBackupRow) => void
}

type KindFilter = 'all' | UnifiedBackupRow['kind']

/**
 * Merged "Backup history" table for both App Backups (Velero) and Database
 * Dumps, sorted newest-first with a Type column and filter. Extracted so the
 * unified Backups page has one history table instead of two near-identical
 * copies.
 */
const BackupHistoryTable = ({
  rows,
  s3Ready,
  busy,
  onDownload,
  onRestore,
  onDelete,
  onDiagnose,
}: BackupHistoryTableProps) => {
  const [filter, setFilter] = useState<KindFilter>('all')

  const filtered = rows
    .filter((r) => filter === 'all' || r.kind === filter)
    .sort((a, b) => (b.timestamp || '').localeCompare(a.timestamp || ''))

  return (
    <div className="bk-panel">
      <div className="bk-panel-header-row">
        <h2 className="bk-h2">Backup history</h2>
        <select
          className="bk-input"
          value={filter}
          onChange={(e) => setFilter(e.target.value as KindFilter)}
        >
          <option value="all">All types</option>
          <option value="app_backup">App Backups</option>
          <option value="db_dump">Database Dumps</option>
        </select>
      </div>
      {filtered.length === 0 ? (
        <div className="empty-state">
          <p>No backups yet.</p>
        </div>
      ) : (
        <table className="bk-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Mode / Engine</th>
              <th>Status</th>
              <th>Size</th>
              <th>Started</th>
              <th>Source</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => (
              <tr key={`${row.kind}-${row.id}`}>
                <td>{row.name}</td>
                <td>{KIND_LABEL[row.kind]}</td>
                <td>
                  {row.subtype}
                  {row.engine ? ` (${row.engine})` : ''}
                </td>
                <td>
                  <DumpStatusBadge status={row.status} />
                  {row.kind === 'db_dump' && (
                    <DumpErrorDetails error={row.error} />
                  )}
                </td>
                <td>{fmtBytes(row.size_bytes)}</td>
                <td>
                  {row.timestamp
                    ? new Date(row.timestamp).toLocaleString()
                    : '—'}
                </td>
                <td>{row.is_imported ? 'imported' : 'on-platform'}</td>
                <td className="bk-actions">
                  {row.kind === 'db_dump' && row.status === 'failed' && (
                    <button
                      className="btn-link"
                      onClick={() => onDiagnose(row)}
                    >
                      Diagnose
                    </button>
                  )}
                  <button
                    className="btn-link"
                    disabled={
                      !s3Ready ||
                      row.status !== 'completed' ||
                      busy === `dl-${row.kind}-${row.id}`
                    }
                    onClick={() => onDownload(row)}
                  >
                    Download
                  </button>
                  <button
                    className="btn-link"
                    disabled={
                      !s3Ready ||
                      row.status !== 'completed' ||
                      busy === `res-${row.kind}-${row.id}`
                    }
                    onClick={() => onRestore(row)}
                  >
                    Restore
                  </button>
                  <button
                    className="btn-link btn-link-danger"
                    disabled={busy === `del-${row.kind}-${row.id}`}
                    onClick={() => onDelete(row)}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

export default BackupHistoryTable
