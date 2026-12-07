import React, { useState, useEffect, useRef } from 'react'
import {
  getBackupCapabilities,
  installVelero,
  getBackups,
  createBackup,
  deleteBackup,
  downloadBackup,
  importBackup,
  getRestores,
  createRestore,
  getBackupSchedules,
  createBackupSchedule,
  deleteBackupSchedule,
  getBackupTargets,
  getCommonBsComponents,
  getDatabases,
  getInferenceDeployments,
  getDumpableDatabases,
  getDatabaseDumps,
  createDatabaseDump,
  deleteDatabaseDump,
  downloadDatabaseDump,
  importDatabaseDump,
  restoreDatabaseDump,
  getDatabaseDumpRestores,
} from '../../services/api'
import { useConfirm } from '../../components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'
import DumpTargetConfigPanel from '@/components/DumpTargetConfig/DumpTargetConfigPanel'
import StorageTargetsTable from '@/components/StorageTarget/StorageTargetsTable'
import BackupHistoryTable, {
  rowFromAppBackup,
  rowFromDatabaseDump,
} from '@/components/BackupHistory/BackupHistoryTable'
import RestoreJobsTable, {
  restoreRowFromAppRestore,
  restoreRowFromDumpRestore,
} from '@/components/BackupHistory/RestoreJobsTable'
import type {
  AppBackup,
  BackupCapabilities,
  BackupSchedule,
  BackupTarget,
  CatalogComponent,
  DatabaseDump,
  DatabaseDumpRestore,
  DumpMethod,
  DumpableTarget,
  RestoreJob,
  UnifiedBackupRow,
} from '@/types/domain'
import '../Cluster/Page.css'
import './Backups.css'

const RUNNING = new Set(['pending', 'running'])

/** Give up polling after this many consecutive failures. */
const MAX_POLL_FAILURES = 3

type BackupKind = 'app_backup' | 'db_dump'

interface AppOption {
  name: string
  label: string
}

interface FlashMessage {
  type: string
  text: string
}

interface BackupsOverviewProps {
  embedded?: boolean
}

// dropdown value encodes both the db and the dump method ("db" | "native")
const keyOf = (d: { db_name: string; method?: DumpMethod | null }) =>
  `${d.db_name}::${d.method || 'db'}`
const splitKey = (v: string): { db_name: string; method: DumpMethod } => {
  const [db_name, method = 'db'] = (v || '').split('::')
  return { db_name, method: method === 'native' ? 'native' : 'db' }
}

const BackupsOverview = ({ embedded = false }: BackupsOverviewProps) => {
  const [caps, setCaps] = useState<BackupCapabilities | null>(null)
  const [apps, setApps] = useState<AppOption[]>([])
  const [backups, setBackups] = useState<AppBackup[]>([])
  const [restores, setRestores] = useState<RestoreJob[]>([])
  const [schedules, setSchedules] = useState<BackupSchedule[]>([])
  const [targets, setTargets] = useState<BackupTarget[]>([])
  const [dumpable, setDumpable] = useState<DumpableTarget[]>([])
  const [dumps, setDumps] = useState<DatabaseDump[]>([])
  const [dumpRestores, setDumpRestores] = useState<DatabaseDumpRestore[]>([])
  const [loading, setLoading] = useState(true)
  const [loadErrors, setLoadErrors] = useState<string[]>([])
  const [dumpableError, setDumpableError] = useState<string | null>(null)
  const [pollStopped, setPollStopped] = useState(false)
  const [msg, setMsg] = useState<FlashMessage | null>(null)
  const [busy, setBusy] = useState('')
  const confirm = useConfirm()
  const pollFailures = useRef(0)

  // create panel
  const [kind, setKind] = useState<BackupKind>('app_backup')
  const [selApp, setSelApp] = useState('')
  const [selMode, setSelMode] = useState('fs')
  const [selDb, setSelDb] = useState('')
  const [importDb, setImportDb] = useState('')
  const [configOpen, setConfigOpen] = useState(false)
  // schedule form (App Backups only — Velero Schedule CRs don't apply to dumps)
  const [schApp, setSchApp] = useState('')
  const [schCron, setSchCron] = useState('0 2 * * *')
  const [schTtl, setSchTtl] = useState('720h0m0s')
  const [schMode, setSchMode] = useState('fs')

  const fileRef = useRef<HTMLInputElement>(null)
  const configRef = useRef<HTMLDivElement>(null)

  const flash = (type: string, text: string) => {
    setMsg({ type, text })
    setTimeout(() => setMsg(null), 6000)
  }

  /**
   * Load every panel's data independently: one dead endpoint must not blank the
   * page, and must not fail silently either. Resolves false when anything
   * failed, so the poller can stop after repeated failures.
   */
  const loadAll = async () => {
    const [c, b, r, s, t, d, dr] = await Promise.allSettled([
      getBackupCapabilities(),
      getBackups(),
      getRestores(),
      getBackupSchedules(),
      getBackupTargets(),
      getDatabaseDumps(),
      getDatabaseDumpRestores(),
    ])
    const errs: string[] = []
    if (c.status === 'fulfilled') setCaps(c.value)
    else
      errs.push(getErrorMessage(c.reason, 'Failed to load backup capabilities'))
    if (b.status === 'fulfilled') setBackups(b.value)
    else errs.push(getErrorMessage(b.reason, 'Failed to load backup history'))
    if (r.status === 'fulfilled') setRestores(r.value)
    else errs.push(getErrorMessage(r.reason, 'Failed to load restore jobs'))
    if (s.status === 'fulfilled') setSchedules(s.value)
    // Schedules are optional context — don't blank the page over it.
    if (t.status === 'fulfilled') setTargets(t.value)
    // Storage targets are optional context too.
    if (d.status === 'fulfilled') setDumps(d.value)
    else errs.push(getErrorMessage(d.reason, 'Failed to load dump history'))
    if (dr.status === 'fulfilled') setDumpRestores(dr.value)
    else
      errs.push(getErrorMessage(dr.reason, 'Failed to load dump restore jobs'))
    setLoadErrors(errs)
    setLoading(false)
    return errs.length === 0
  }

  const loadApps = async () => {
    try {
      const [comps, dbs, inf] = await Promise.all([
        getCommonBsComponents().catch(() => []),
        getDatabases().catch(() => []),
        getInferenceDeployments().catch(() => []),
      ])
      const installed = (list: CatalogComponent[], kindLabel: string) =>
        (list || [])
          .filter(
            (x) =>
              x.status === 'installed' ||
              x.installation_state === 'completed' ||
              x.status === 'running',
          )
          .map((x) => ({
            name: x.name,
            label: `${x.app_name || x.name} (${kindLabel})`,
          }))
      const combined = [
        ...installed(comps, 'app').filter((x) => x.name !== 'velero'),
        ...installed(dbs, 'db'),
        ...(inf || []).map((d) => ({
          name: d.name,
          label: `${d.name} (serving)`,
        })),
      ]
      setApps(combined)
      if (combined.length && !selApp) setSelApp(combined[0].name)
      if (combined.length && !schApp) setSchApp(combined[0].name)
    } catch {
      /* non-fatal */
    }
  }

  const loadDumpable = async () => {
    try {
      const list = await getDumpableDatabases()
      setDumpableError(null)
      setDumpable(list)
      if (list.length && !selDb) setSelDb(keyOf(list[0]))
      if (list.length && !importDb) setImportDb(keyOf(list[0]))
    } catch (err) {
      setDumpableError(
        getErrorMessage(err, 'Failed to load the list of dumpable databases'),
      )
    }
  }

  const retryLoad = () => {
    pollFailures.current = 0
    setPollStopped(false)
    loadAll()
    loadDumpable()
  }

  useEffect(() => {
    loadAll()
    loadApps()
    loadDumpable()
  }, [])

  // Poll while any backup/dump/restore is in flight.
  useEffect(() => {
    if (pollStopped) return
    const inFlight =
      backups.some((b) => RUNNING.has((b.status || '').toLowerCase())) ||
      restores.some((r) => RUNNING.has((r.status || '').toLowerCase())) ||
      dumps.some((d) => RUNNING.has((d.status || '').toLowerCase())) ||
      dumpRestores.some((r) => RUNNING.has((r.status || '').toLowerCase()))
    if (!inFlight) return
    const id = setInterval(async () => {
      const ok = await loadAll()
      if (ok) {
        pollFailures.current = 0
        return
      }
      pollFailures.current += 1
      if (pollFailures.current >= MAX_POLL_FAILURES) setPollStopped(true)
    }, 4000)
    return () => clearInterval(id)
  }, [backups, restores, dumps, dumpRestores, pollStopped])

  const withBusy = async (
    key: string,
    fn: () => Promise<unknown>,
    ok?: string,
  ) => {
    try {
      setBusy(key)
      await fn()
      if (ok) flash('success', ok)
      await loadAll()
    } catch (err) {
      flash('error', getErrorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const handleInstallVelero = () =>
    withBusy(
      'velero',
      installVelero,
      'Velero installation started — this may take a few minutes.',
    )

  const handleCreate = () => {
    if (kind === 'app_backup') {
      if (!selApp) return flash('error', 'Select an app to back up')
      return withBusy(
        'create',
        () => createBackup(selApp, selMode),
        `Backup of ${selApp} started`,
      )
    }
    if (!selDb) return flash('error', 'Select a database to dump')
    const { db_name, method } = splitKey(selDb)
    return withBusy(
      'create',
      () => createDatabaseDump(db_name, method),
      `Dump of ${db_name} (${method}) started`,
    )
  }

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (kind === 'app_backup') {
      await withBusy(
        'import',
        () => importBackup(file),
        `Imported ${file.name}`,
      )
    } else {
      if (!importDb) {
        flash('error', 'Select the target database for this dump')
        return
      }
      const { db_name, method } = splitKey(importDb)
      await withBusy(
        'import',
        () => importDatabaseDump(file, db_name, method),
        `Imported ${file.name}`,
      )
    }
    if (fileRef.current) fileRef.current.value = ''
  }

  const handleDelete = async (row: UnifiedBackupRow) => {
    const label = row.kind === 'app_backup' ? 'backup' : 'dump'
    if (
      !(await confirm({
        title: `Delete ${label}`,
        message: `Delete ${label} for "${row.name}"? This removes it from the store.`,
        confirmLabel: 'Delete',
        danger: true,
      }))
    )
      return
    const key = `del-${row.kind}-${row.id}`
    if (row.kind === 'app_backup') {
      return withBusy(key, () => deleteBackup(row.id), 'Backup deleted')
    }
    return withBusy(key, () => deleteDatabaseDump(row.id), 'Dump deleted')
  }

  const handleRestore = async (row: UnifiedBackupRow) => {
    const key = `res-${row.kind}-${row.id}`
    if (row.kind === 'app_backup') {
      const backup = row.source as AppBackup
      if (
        !(await confirm({
          title: 'Restore backup',
          message: `Restore "${row.name}" in place from backup "${backup.velero_backup_name}"? Existing resources may be overwritten.`,
          confirmLabel: 'Restore',
          danger: true,
        }))
      )
        return
      return withBusy(
        key,
        () =>
          createRestore({
            source_backup_name: backup.velero_backup_name,
            mode: row.is_imported ? 'imported' : 'in_place',
          }),
        'Restore started',
      )
    }
    if (
      !(await confirm({
        title: 'Restore dump',
        message: `Restore "${row.name}" from this dump? Existing data will be overwritten.`,
        confirmLabel: 'Restore',
        danger: true,
      }))
    )
      return
    return withBusy(key, () => restoreDatabaseDump(row.id), 'Restore started')
  }

  const handleDownload = (row: UnifiedBackupRow) => {
    const key = `dl-${row.kind}-${row.id}`
    if (row.kind === 'app_backup') {
      const backup = row.source as AppBackup
      return withBusy(key, () =>
        downloadBackup(row.id, backup.velero_backup_name),
      )
    }
    const dump = row.source as DatabaseDump
    return withBusy(key, () =>
      downloadDatabaseDump(
        row.id,
        `${row.name}-${row.id}.${dump.ext || 'dump'}`,
      ),
    )
  }

  /** Retarget the config panel at a failed dump row and bring it into view. */
  const handleDiagnose = (row: UnifiedBackupRow) => {
    setKind('db_dump')
    setSelDb(keyOf({ db_name: row.name, method: row.subtype as DumpMethod }))
    setConfigOpen(true)
    // jsdom (and older browsers) don't implement scrollIntoView.
    configRef.current?.scrollIntoView?.({ block: 'nearest' })
  }

  const handleAddSchedule = () => {
    if (!schApp) return flash('error', 'Select an app')
    return withBusy(
      'sched',
      () =>
        createBackupSchedule({
          app_name: schApp,
          cron: schCron,
          mode: schMode,
          ttl: schTtl,
        }),
      'Schedule created',
    )
  }

  const handleDeleteSchedule = async (s: BackupSchedule) => {
    if (
      !(await confirm({
        title: 'Delete schedule',
        message: `Delete schedule for "${s.app_name}"?`,
        confirmLabel: 'Delete',
        danger: true,
      }))
    )
      return
    return withBusy(
      `dsch-${s.id}`,
      () => deleteBackupSchedule(s.id),
      'Schedule deleted',
    )
  }

  if (loading) {
    if (embedded) {
      return (
        <div className="page-content">
          <div className="bk-loading">Loading backups…</div>
        </div>
      )
    }
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Backups</h1>
        </div>
        <div className="page-content">
          <div className="bk-loading">Loading backups…</div>
        </div>
      </div>
    )
  }

  const veleroInstalled = caps?.velero_installed
  const csiAvailable = caps?.csi_available
  const s3Ready = !!caps?.s3_ready

  const historyRows: UnifiedBackupRow[] = [
    ...backups.map(rowFromAppBackup),
    ...dumps.map(rowFromDatabaseDump),
  ]
  const restoreRows = [
    ...restores.map(restoreRowFromAppRestore),
    ...dumpRestores.map(restoreRowFromDumpRestore),
  ]

  return (
    <div className={embedded ? '' : 'page-container overview-with-spacing'}>
      <div className="page-header">
        {!embedded && (
          <div className="page-header-title-row">
            <h1>Backups</h1>
          </div>
        )}
        <p className="page-description">
          Back up, schedule, download, import and restore stateful apps and
          databases — both volume-level Velero backups and logical,
          application-consistent database dumps (pg_dump / RDB / snapshot /
          SQLite).
        </p>
      </div>

      <div className="page-content components-content">
        {loadErrors.map((e, i) => (
          <div className="error-message" key={`load-err-${i}`}>
            {e}
          </div>
        ))}
        {pollStopped && (
          <div className="bk-warning">
            Stopped refreshing automatically after {MAX_POLL_FAILURES} failed
            attempts — the backups API is not responding.{' '}
            <button type="button" className="btn-link" onClick={retryLoad}>
              Retry
            </button>
          </div>
        )}
        {msg && (
          <div
            className={msg.type === 'error' ? 'error-message' : 'bk-success'}
          >
            {msg.text}
          </div>
        )}

        {!s3Ready && (
          <div className="bk-warning">
            S3 storage not ready/installed — backups and dumps are disabled
            until object storage (Garage) is available.
            {caps?.s3_reason ? ` (${caps.s3_reason})` : ''}
          </div>
        )}

        {/* Capabilities */}
        <div className="bk-panel">
          <div className="bk-caps">
            <span
              className={`bk-pill ${veleroInstalled ? 'bk-pill-on' : 'bk-pill-off'}`}
            >
              Velero: {veleroInstalled ? 'installed' : 'not installed'}
            </span>
            <span
              className={`bk-pill ${csiAvailable ? 'bk-pill-on' : 'bk-pill-off'}`}
            >
              CSI snapshots: {csiAvailable ? 'available' : 'unavailable'}
            </span>
            {!veleroInstalled && (
              <button
                className="btn btn-primary"
                disabled={busy === 'velero'}
                onClick={handleInstallVelero}
              >
                {busy === 'velero' ? 'Installing…' : 'Install Velero'}
              </button>
            )}
          </div>
        </div>

        {/* Create backup / dump */}
        <div className="bk-panel">
          <h2 className="bk-h2">Create a backup</h2>
          <div className="bk-form-row">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as BackupKind)}
              className="bk-input"
            >
              <option value="app_backup">App Backup (Velero)</option>
              <option value="db_dump">Database Dump</option>
            </select>

            {kind === 'app_backup' ? (
              <>
                <select
                  value={selApp}
                  onChange={(e) => setSelApp(e.target.value)}
                  className="bk-input"
                >
                  {apps.length === 0 && (
                    <option value="">No installed apps</option>
                  )}
                  {apps.map((a) => (
                    <option key={a.name} value={a.name}>
                      {a.label}
                    </option>
                  ))}
                </select>
                <select
                  value={selMode}
                  onChange={(e) => setSelMode(e.target.value)}
                  className="bk-input"
                >
                  <option value="fs">Filesystem (Kopia)</option>
                  <option value="csi" disabled={!csiAvailable}>
                    CSI snapshot{!csiAvailable ? ' (unavailable)' : ''}
                  </option>
                </select>
              </>
            ) : (
              <select
                value={selDb}
                onChange={(e) => setSelDb(e.target.value)}
                className="bk-input"
              >
                {dumpable.length === 0 && (
                  <option value="">No dumpable databases</option>
                )}
                {dumpable.map((d) => (
                  <option key={keyOf(d)} value={keyOf(d)}>
                    {d.label || `${d.db_name} (${d.method})`}
                  </option>
                ))}
              </select>
            )}

            <button
              className="btn btn-primary"
              disabled={
                kind === 'app_backup'
                  ? !veleroInstalled || !s3Ready || busy === 'create'
                  : !dumpable.length || !s3Ready || busy === 'create'
              }
              onClick={handleCreate}
            >
              {busy === 'create'
                ? 'Starting…'
                : kind === 'app_backup'
                  ? 'Backup now'
                  : 'Dump now'}
            </button>

            {kind === 'db_dump' && (
              <select
                value={importDb}
                onChange={(e) => setImportDb(e.target.value)}
                className="bk-input"
              >
                {dumpable.length === 0 && <option value="">—</option>}
                {dumpable.map((d) => (
                  <option key={keyOf(d)} value={keyOf(d)}>
                    import target: {d.label || `${d.db_name} (${d.method})`}
                  </option>
                ))}
              </select>
            )}

            <label
              className={`btn btn-secondary bk-import-btn${!s3Ready ? ' btn-disabled' : ''}`}
            >
              {kind === 'app_backup' ? 'Import backup' : 'Import dump'}
              <input
                ref={fileRef}
                type="file"
                accept={
                  kind === 'app_backup' ? '.weaverbackup,.tar,.gz' : undefined
                }
                style={{ display: 'none' }}
                disabled={!s3Ready}
                onChange={handleImport}
              />
            </label>
          </div>

          {kind === 'app_backup' && !veleroInstalled && (
            <p className="bk-hint">Install Velero to enable app backups.</p>
          )}
          {kind === 'db_dump' && dumpableError && (
            <div className="bk-warning">
              {dumpableError}{' '}
              <button type="button" className="btn-link" onClick={loadDumpable}>
                Retry
              </button>
            </div>
          )}
          {kind === 'db_dump' && !dumpable.length && !dumpableError && (
            <p className="bk-hint">
              Install a supported database or app (Postgres, Redis, Qdrant, n8n,
              gitea, Open WebUI) to enable dumps.
            </p>
          )}

          {kind === 'db_dump' && (
            <div className="bk-dump-config" ref={configRef}>
              {selDb && (
                <DumpTargetConfigPanel
                  dbName={splitKey(selDb).db_name}
                  method={splitKey(selDb).method}
                  onMethodChange={(m: DumpMethod) =>
                    setSelDb(
                      keyOf({ db_name: splitKey(selDb).db_name, method: m }),
                    )
                  }
                  targets={dumpable}
                  variant="inline"
                  open={configOpen}
                  onOpenChange={setConfigOpen}
                />
              )}
            </div>
          )}
        </div>

        {/* Backup history */}
        <BackupHistoryTable
          rows={historyRows}
          s3Ready={s3Ready}
          busy={busy}
          onDownload={handleDownload}
          onRestore={handleRestore}
          onDelete={handleDelete}
          onDiagnose={handleDiagnose}
        />

        {/* Restores */}
        <RestoreJobsTable rows={restoreRows} />

        {/* Schedules (App Backups only) */}
        <div className="bk-panel">
          <h2 className="bk-h2">Scheduled backups</h2>
          <div className="bk-form-row">
            <select
              value={schApp}
              onChange={(e) => setSchApp(e.target.value)}
              className="bk-input"
            >
              {apps.map((a) => (
                <option key={a.name} value={a.name}>
                  {a.label}
                </option>
              ))}
            </select>
            <select
              value={schMode}
              onChange={(e) => setSchMode(e.target.value)}
              className="bk-input"
            >
              <option value="fs">Filesystem (Kopia)</option>
              <option value="csi" disabled={!csiAvailable}>
                CSI snapshot{!csiAvailable ? ' (unavailable)' : ''}
              </option>
            </select>
            <input
              className="bk-input"
              value={schCron}
              onChange={(e) => setSchCron(e.target.value)}
              placeholder="cron e.g. 0 2 * * *"
            />
            <input
              className="bk-input"
              value={schTtl}
              onChange={(e) => setSchTtl(e.target.value)}
              placeholder="retention e.g. 720h0m0s"
            />
            <button
              className="btn btn-primary"
              disabled={!veleroInstalled || !s3Ready || busy === 'sched'}
              onClick={handleAddSchedule}
            >
              Add schedule
            </button>
          </div>
          {schedules.length > 0 && (
            <table className="bk-table">
              <thead>
                <tr>
                  <th>App</th>
                  <th>Cron</th>
                  <th>Mode</th>
                  <th>Retention</th>
                  <th>Enabled</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {schedules.map((s) => (
                  <tr key={s.id}>
                    <td>{s.app_name}</td>
                    <td>
                      <code>{s.cron}</code>
                    </td>
                    <td>{s.mode}</td>
                    <td>{s.ttl as string}</td>
                    <td>{s.enabled ? 'yes' : 'no'}</td>
                    <td>
                      <button
                        className="btn-link btn-link-danger"
                        onClick={() => handleDeleteSchedule(s)}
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

        {/* Storage targets */}
        <StorageTargetsTable
          targets={targets}
          onSaved={loadAll}
          flash={flash}
        />
      </div>
    </div>
  )
}

export default BackupsOverview
