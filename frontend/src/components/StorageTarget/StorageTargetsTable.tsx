import { useState } from 'react'
import { createBackupTarget, deleteBackupTarget } from '@/services/api'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'
import type { BackupTarget } from '@/types/domain'

interface StorageTargetsTableProps {
  targets: BackupTarget[]
  onSaved: () => unknown
  flash: (type: string, text: string) => void
}

interface TargetForm {
  name: string
  type: string
  endpoint: string
  bucket: string
  region: string
  access_key: string
  secret_key: string
  is_default: boolean
  [key: string]: unknown
}

const emptyForm: TargetForm = {
  name: '',
  type: 'external_s3',
  endpoint: '',
  bucket: '',
  region: 'us-east-1',
  access_key: '',
  secret_key: '',
  is_default: false,
}

/**
 * Full CRUD list of every configured storage target (the Garage default plus
 * any external S3 targets added for cross-cluster restore). Extracted from
 * `pages/Backups/Overview.tsx` — a superset of `StorageTargetPanel` (which only
 * edits the single default target in place), so this is what the unified
 * Backups page uses; `StorageTargetPanel` stays as-is for `AppConfigs`.
 */
const StorageTargetsTable = ({
  targets,
  onSaved,
  flash,
}: StorageTargetsTableProps) => {
  const [tgt, setTgt] = useState<TargetForm>(emptyForm)
  const [busy, setBusy] = useState('')
  const confirm = useConfirm()

  const handleAddTarget = async () => {
    if (!tgt.name || !tgt.endpoint || !tgt.bucket) {
      flash('error', 'name, endpoint and bucket are required')
      return
    }
    setBusy('tgt')
    try {
      await createBackupTarget(tgt)
      flash('success', 'Storage target added')
      setTgt(emptyForm)
      await onSaved()
    } catch (err) {
      flash('error', getErrorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const handleDeleteTarget = async (t: BackupTarget) => {
    if (
      !(await confirm({
        title: 'Delete target',
        message: `Delete target "${t.name}"?`,
        confirmLabel: 'Delete',
        danger: true,
      }))
    )
      return
    setBusy(`dtgt-${t.id}`)
    try {
      await deleteBackupTarget(t.id)
      flash('success', 'Target deleted')
      await onSaved()
    } catch (err) {
      flash('error', getErrorMessage(err))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="bk-panel">
      <h2 className="bk-h2">Storage targets</h2>
      <table className="bk-table">
        <thead>
          <tr>
            <th>Name</th>
            <th>Type</th>
            <th>Endpoint</th>
            <th>Bucket</th>
            <th>Default</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {targets.length === 0 && (
            <tr>
              <td colSpan={6} className="bk-muted">
                No targets — the Garage default is created when Velero is
                installed.
              </td>
            </tr>
          )}
          {targets.map((t) => (
            <tr key={t.id}>
              <td>{t.name}</td>
              <td>{t.type}</td>
              <td className="bk-mono">{t.endpoint}</td>
              <td>{t.bucket}</td>
              <td>{t.is_default ? '★' : ''}</td>
              <td>
                <button
                  className="btn-link btn-link-danger"
                  disabled={busy === `dtgt-${t.id}`}
                  onClick={() => handleDeleteTarget(t)}
                >
                  Delete
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="bk-details">
        <summary>Add external S3 target (for cross-cluster restore)</summary>
        <div className="bk-form-grid">
          <input
            className="bk-input"
            placeholder="name"
            value={tgt.name}
            onChange={(e) => setTgt({ ...tgt, name: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="endpoint (s3Url)"
            value={tgt.endpoint}
            onChange={(e) => setTgt({ ...tgt, endpoint: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="bucket"
            value={tgt.bucket}
            onChange={(e) => setTgt({ ...tgt, bucket: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="region"
            value={tgt.region}
            onChange={(e) => setTgt({ ...tgt, region: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="access key"
            value={tgt.access_key}
            onChange={(e) => setTgt({ ...tgt, access_key: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="secret key"
            type="password"
            value={tgt.secret_key}
            onChange={(e) => setTgt({ ...tgt, secret_key: e.target.value })}
          />
          <label className="bk-check">
            <input
              type="checkbox"
              checked={tgt.is_default}
              onChange={(e) => setTgt({ ...tgt, is_default: e.target.checked })}
            />{' '}
            default
          </label>
          <button
            className="btn btn-primary"
            disabled={busy === 'tgt'}
            onClick={handleAddTarget}
          >
            Add target
          </button>
        </div>
      </details>
    </div>
  )
}

export default StorageTargetsTable
