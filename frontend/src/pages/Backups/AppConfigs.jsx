import React, { useState, useEffect, useRef } from 'react'
import {
  getConfigBackupable, getConfigBackups, createConfigBackup, deleteConfigBackup,
  downloadConfigBackup, importConfigBackup, restoreConfigBackup, getConfigBackupRestores,
  getBackupCapabilities,
} from '../../services/api'
import { useConfirm } from '../../components/ConfirmDialog/ConfirmDialog'
import { DumpStatusBadge } from '@/components/DumpStatus/DumpStatusBadge'
import { fmtBytes } from '@/utils/format'
import '../Cluster/Page.css'
import './Backups.css'

const RUNNING = new Set(['pending', 'running'])

const AppConfigs = ({ embedded = false }) => {
  const [backupable, setBackupable] = useState([])
  const [backups, setBackups] = useState([])
  const [restores, setRestores] = useState([])
  const [caps, setCaps] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState('')
  const [selApp, setSelApp] = useState('')
  const [importApp, setImportApp] = useState('')
  const fileRef = useRef(null)
  const confirm = useConfirm()

  const flash = (type, text) => { setMsg({ type, text }); setTimeout(() => setMsg(null), 6000) }

  const loadAll = async () => {
    try {
      const [b, r, c] = await Promise.all([
        getConfigBackups().catch(() => []),
        getConfigBackupRestores().catch(() => []),
        getBackupCapabilities().catch(() => ({ s3_ready: false })),
      ])
      setBackups(b); setRestores(r); setCaps(c)
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to load config backups')
    } finally {
      setLoading(false)
    }
  }

  const loadBackupable = async () => {
    try {
      const list = await getConfigBackupable().catch(() => [])
      setBackupable(list)
      if (list.length && !selApp) setSelApp(list[0].app_name)
      if (list.length && !importApp) setImportApp(list[0].app_name)
    } catch { /* non-fatal */ }
  }

  useEffect(() => { loadAll(); loadBackupable() }, [])

  useEffect(() => {
    const inFlight = backups.some((b) => RUNNING.has((b.status || '').toLowerCase()))
      || restores.some((r) => RUNNING.has((r.status || '').toLowerCase()))
    if (!inFlight) return
    const id = setInterval(loadAll, 4000)
    return () => clearInterval(id)
  }, [backups, restores])

  const withBusy = async (key, fn, ok) => {
    try { setBusy(key); await fn(); if (ok) flash('success', ok); await loadAll() }
    catch (err) { flash('error', err.response?.data?.detail || err.message) }
    finally { setBusy('') }
  }

  const handleBackupNow = () => {
    if (!selApp) return flash('error', 'Select an app to back up')
    return withBusy('backup', () => createConfigBackup(selApp), `Config backup of ${selApp} started`)
  }

  const handleDelete = async (b) => {
    if (!(await confirm({ title: 'Delete config backup', message: `Delete config backup for "${b.app_name}"? This removes the file from the store.`, confirmLabel: 'Delete', danger: true }))) return
    return withBusy(`del-${b.id}`, () => deleteConfigBackup(b.id), 'Config backup deleted')
  }

  const handleRestore = async (b) => {
    if (!(await confirm({ title: 'Restore app config', message: `Re-apply the ConfigMaps & Secrets for "${b.app_name}" from this backup? Existing config will be overwritten and the app will be rolled to pick it up.`, confirmLabel: 'Restore', danger: true }))) return
    return withBusy(`res-${b.id}`, () => restoreConfigBackup(b.id), 'Config restore started')
  }

  const handleDownload = (b) => withBusy(`dl-${b.id}`, () => downloadConfigBackup(b.id, `${b.app_name}-config-${b.id}.${b.ext || 'yaml.gz'}`))

  const handleImport = async (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!importApp) { flash('error', 'Select the target app for this backup'); return }
    await withBusy('import', () => importConfigBackup(file, importApp), `Imported ${file.name}`)
    if (fileRef.current) fileRef.current.value = ''
  }

  if (loading) {
    if (embedded) {
      return <div className="page-content"><div className="bk-loading">Loading app configs…</div></div>
    }
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header"><h1>App Configs</h1></div>
        <div className="page-content"><div className="bk-loading">Loading app configs…</div></div>
      </div>
    )
  }

  const s3Ready = !!caps?.s3_ready

  return (
    <div className={embedded ? '' : 'page-container overview-with-spacing'}>
      <div className="page-header">
        {!embedded && <div className="page-header-title-row"><h1>App Configs</h1></div>}
        <p className="page-description">
          Back up an app's Kubernetes configuration — its ConfigMaps and Secrets — as a portable file
          you can download, import and restore. Complements the Database Dumps (which back up an app's data).
        </p>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}
        {msg && <div className={msg.type === 'error' ? 'error-message' : 'bk-success'}>{msg.text}</div>}

        {!s3Ready && (
          <div className="bk-warning">
            S3 storage not ready/installed — config backups are disabled until object storage (Garage) is available.
            {caps?.s3_reason ? ` (${caps.s3_reason})` : ''}
          </div>
        )}

        {/* Back up now */}
        <div className="bk-panel">
          <h2 className="bk-h2">Back up an app's config</h2>
          <div className="bk-form-row">
            <select value={selApp} onChange={(e) => setSelApp(e.target.value)} className="bk-input">
              {backupable.length === 0 && <option value="">No installed apps</option>}
              {backupable.map((a) => (
                <option key={a.app_name} value={a.app_name}>{a.label || a.app_name}</option>
              ))}
            </select>
            <button className="btn btn-primary" disabled={!backupable.length || !s3Ready || busy === 'backup'} onClick={handleBackupNow}>
              {busy === 'backup' ? 'Starting…' : 'Back up now'}
            </button>
            <select value={importApp} onChange={(e) => setImportApp(e.target.value)} className="bk-input">
              {backupable.length === 0 && <option value="">—</option>}
              {backupable.map((a) => (
                <option key={a.app_name} value={a.app_name}>import target: {a.label || a.app_name}</option>
              ))}
            </select>
            <label className={`btn btn-secondary bk-import-btn${!s3Ready ? ' btn-disabled' : ''}`}>
              Import config
              <input ref={fileRef} type="file" accept=".yaml.gz,.gz,.yaml,.yml" style={{ display: 'none' }} disabled={!s3Ready} onChange={handleImport} />
            </label>
          </div>
          {!backupable.length && <p className="bk-hint">Install an app to enable config backups.</p>}
        </div>

        {/* Backup history */}
        <div className="bk-panel">
          <h2 className="bk-h2">Config backup history</h2>
          {backups.length === 0 ? (
            <div className="empty-state"><p>No config backups yet.</p></div>
          ) : (
            <table className="bk-table">
              <thead>
                <tr><th>App</th><th>Objects</th><th>Status</th><th>Size</th><th>Created</th><th>Source</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {backups.map((b) => (
                  <tr key={b.id}>
                    <td>{b.app_name}</td>
                    <td>{b.resource_count != null ? b.resource_count : '—'}</td>
                    <td><DumpStatusBadge status={b.status} />{b.error && <div className="bk-err-text" title={b.error}>{b.error.slice(0, 80)}</div>}</td>
                    <td>{fmtBytes(b.size_bytes)}</td>
                    <td>{b.created_at ? new Date(b.created_at).toLocaleString() : '—'}</td>
                    <td>{b.is_imported ? 'imported' : 'on-cluster'}</td>
                    <td className="bk-actions">
                      <button className="btn-link" disabled={!s3Ready || b.status !== 'completed' || busy === `dl-${b.id}`} onClick={() => handleDownload(b)}>Download</button>
                      <button className="btn-link" disabled={!s3Ready || b.status !== 'completed' || busy === `res-${b.id}`} onClick={() => handleRestore(b)}>Restore</button>
                      <button className="btn-link btn-link-danger" disabled={busy === `del-${b.id}`} onClick={() => handleDelete(b)}>Delete</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Restore jobs */}
        {restores.length > 0 && (
          <div className="bk-panel">
            <h2 className="bk-h2">Restore jobs</h2>
            <table className="bk-table">
              <thead><tr><th>App</th><th>Namespace</th><th>Status</th><th>Created</th><th>Logs</th></tr></thead>
              <tbody>
                {restores.map((r) => (
                  <tr key={r.id}>
                    <td>{r.app_name}</td>
                    <td>{r.namespace}</td>
                    <td><DumpStatusBadge status={r.status} /></td>
                    <td>{r.created_at ? new Date(r.created_at).toLocaleString() : '—'}</td>
                    <td className="bk-err-text" title={r.logs || ''}>{(r.logs || '').slice(0, 80)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

export default AppConfigs
