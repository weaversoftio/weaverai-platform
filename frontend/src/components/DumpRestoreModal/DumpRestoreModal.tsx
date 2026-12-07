import { useEffect, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import {
  getDumpableDatabases,
  getDatabaseDumps,
  createDatabaseDump,
  deleteDatabaseDump,
  downloadDatabaseDump,
  importDatabaseDump,
  restoreDatabaseDump,
} from '../../services/api'
import { useConfirm } from '../ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'
import { DumpStatusBadge } from '@/components/DumpStatus/DumpStatusBadge'
import { DumpErrorDetails } from '@/components/DumpStatus/DumpErrorDetails'
import DumpTargetConfigPanel from '@/components/DumpTargetConfig/DumpTargetConfigPanel'
import type { DatabaseDump } from '@/types/domain'
import '../../pages/Backups/Backups.css'

const RUNNING = new Set(['pending', 'running'])

/** Give up polling after this many consecutive failures. */
const MAX_POLL_FAILURES = 3

interface FlashMessage {
  type: string
  text: string
}

interface Props {
  open: boolean
  dbName: string
  onClose: () => void
}

/**
 * Per-database Dump / Restore modal. Renders nothing unless `open`.
 * `dbName` is the installed component name (e.g. "percona-postgres").
 */
const DumpRestoreModal = ({ open, dbName, onClose }: Props) => {
  const [supported, setSupported] = useState<boolean | null>(null) // null=loading, false=unsupported
  const [engine, setEngine] = useState<string | null>(null)
  const [dumps, setDumps] = useState<DatabaseDump[]>([])
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState<FlashMessage | null>(null)
  const [loadErrors, setLoadErrors] = useState<string[]>([])
  const [pollStopped, setPollStopped] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const pollFailures = useRef(0)
  const confirm = useConfirm()

  const flash = (type: string, text: string) => {
    setMsg({ type, text })
    setTimeout(() => setMsg(null), 5000)
  }

  /**
   * Both halves load independently and neither failure is swallowed: a dead
   * `dumpable` endpoint used to look exactly like "not supported".
   */
  const load = async () => {
    const [dumpable, list] = await Promise.allSettled([
      getDumpableDatabases(),
      getDatabaseDumps(dbName),
    ])
    const errs: string[] = []
    if (dumpable.status === 'fulfilled') {
      const match = (dumpable.value || []).find((d) => d.db_name === dbName)
      setSupported(!!match)
      setEngine(match?.engine || null)
    } else {
      errs.push(
        getErrorMessage(
          dumpable.reason,
          'Failed to check whether this database supports dumps',
        ),
      )
    }
    if (list.status === 'fulfilled') setDumps(list.value)
    else
      errs.push(getErrorMessage(list.reason, 'Failed to load existing dumps'))
    setLoadErrors(errs)
    return errs.length === 0
  }

  useEffect(() => {
    if (!open) return
    setSupported(null)
    setLoadErrors([])
    setPollStopped(false)
    pollFailures.current = 0
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, dbName])

  useEffect(() => {
    if (!open || pollStopped) return
    const inFlight = dumps.some((d) =>
      RUNNING.has((d.status || '').toLowerCase()),
    )
    if (!inFlight) return
    const id = setInterval(async () => {
      try {
        const rows = await getDatabaseDumps(dbName)
        pollFailures.current = 0
        setDumps(rows)
      } catch {
        pollFailures.current += 1
        if (pollFailures.current >= MAX_POLL_FAILURES) setPollStopped(true)
      }
    }, 4000)
    return () => clearInterval(id)
  }, [open, dumps, dbName, pollStopped])

  const withBusy = async (
    key: string,
    fn: () => Promise<unknown>,
    ok?: string,
  ) => {
    try {
      setBusy(key)
      await fn()
      if (ok) flash('success', ok)
      await load()
    } catch (err) {
      flash('error', getErrorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const handleDump = () =>
    withBusy(
      'dump',
      () => createDatabaseDump(dbName),
      `Dump of ${dbName} started`,
    )
  const handleDownload = (d: DatabaseDump) =>
    withBusy(`dl-${d.id}`, () =>
      downloadDatabaseDump(d.id, `${d.db_name}-${d.id}.${d.ext || 'dump'}`),
    )
  const handleDelete = async (d: DatabaseDump) => {
    if (
      !(await confirm({
        title: 'Delete dump',
        message: 'Delete this dump file?',
        confirmLabel: 'Delete',
        danger: true,
      }))
    )
      return
    return withBusy(
      `del-${d.id}`,
      () => deleteDatabaseDump(d.id),
      'Dump deleted',
    )
  }
  const handleRestore = async (d: DatabaseDump) => {
    if (
      !(await confirm({
        title: 'Restore dump',
        message: `Restore "${dbName}" from this dump? Existing data will be overwritten.`,
        confirmLabel: 'Restore',
        danger: true,
      }))
    )
      return
    return withBusy(
      `res-${d.id}`,
      () => restoreDatabaseDump(d.id),
      'Restore started',
    )
  }
  const handleImport = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    await withBusy(
      'import',
      () => importDatabaseDump(file, dbName),
      `Imported ${file.name}`,
    )
    if (fileRef.current) fileRef.current.value = ''
  }

  if (!open) return null

  return (
    <div className="bk-modal-overlay" onClick={onClose}>
      <div className="bk-modal" onClick={(e) => e.stopPropagation()}>
        <div className="bk-modal-header">
          <h2 className="bk-h2">
            Dump / Restore — {dbName}
            {engine ? ` (${engine})` : ''}
          </h2>
          <button type="button" className="btn-link" onClick={onClose}>
            ✕
          </button>
        </div>

        {msg && (
          <div
            className={msg.type === 'error' ? 'error-message' : 'bk-success'}
          >
            {msg.text}
          </div>
        )}

        {loadErrors.length > 0 && (
          <div className="bk-warning">
            {loadErrors.map((e, i) => (
              <div key={`load-err-${i}`}>{e}</div>
            ))}
            <button type="button" className="btn-link" onClick={load}>
              Retry
            </button>
          </div>
        )}
        {pollStopped && (
          <div className="bk-warning">
            Stopped refreshing automatically after {MAX_POLL_FAILURES} failed
            attempts.
          </div>
        )}

        {supported === null && loadErrors.length === 0 && (
          <p>Checking dump support…</p>
        )}
        {supported === false && (
          <p className="bk-hint">
            Logical dump/restore is not supported for this database.
          </p>
        )}

        {/* Still render the body when support could not be determined — a
            failed probe must not look like "unsupported". */}
        {(supported === true ||
          (supported === null && loadErrors.length > 0)) && (
          <>
            <DumpTargetConfigPanel dbName={dbName} variant="inline" />

            <div className="bk-form-row">
              <button
                className="btn btn-primary"
                disabled={busy === 'dump'}
                onClick={handleDump}
              >
                {busy === 'dump' ? 'Starting…' : 'Dump now'}
              </button>
              <label className="btn btn-secondary bk-import-btn">
                Import &amp; register
                <input
                  ref={fileRef}
                  type="file"
                  style={{ display: 'none' }}
                  onChange={handleImport}
                />
              </label>
            </div>

            {dumps.length === 0 ? (
              <div className="empty-state">
                <p>No dumps yet.</p>
              </div>
            ) : (
              <table className="bk-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Created</th>
                    <th>Source</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {dumps.map((d: DatabaseDump) => (
                    <tr key={d.id}>
                      <td>
                        <DumpStatusBadge status={d.status} />
                        <DumpErrorDetails error={d.error} />
                      </td>
                      <td>
                        {d.created_at
                          ? new Date(d.created_at).toLocaleString()
                          : '—'}
                      </td>
                      <td>{d.is_imported ? 'imported' : 'on-cluster'}</td>
                      <td className="bk-actions">
                        <button
                          className="btn-link"
                          disabled={
                            d.status !== 'completed' || busy === `dl-${d.id}`
                          }
                          onClick={() => handleDownload(d)}
                        >
                          Download
                        </button>
                        <button
                          className="btn-link"
                          disabled={
                            d.status !== 'completed' || busy === `res-${d.id}`
                          }
                          onClick={() => handleRestore(d)}
                        >
                          Restore
                        </button>
                        <button
                          className="btn-link btn-link-danger"
                          disabled={busy === `del-${d.id}`}
                          onClick={() => handleDelete(d)}
                        >
                          Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </div>
  )
}

export default DumpRestoreModal
