import { useState } from 'react'
import {
  createBackupTarget,
  updateBackupTarget,
} from '../../services/api/backups'
import { getErrorMessage } from '@/utils/errors'
import type { BackupTarget } from '@/types/domain'

interface StorageTargetPanelProps {
  /** All configured targets — the default one (is_default) is what dumps use. */
  targets: BackupTarget[]
  /** Whether the backend currently reports S3 as usable (drives the CTA copy). */
  s3Ready: boolean
  /** Refetch targets + capabilities after a save. */
  onSaved: () => unknown
  flash: (type: string, text: string) => void
}

interface FormState {
  name: string
  type: string
  endpoint: string
  bucket: string
  region: string
  access_key: string
  secret_key: string
}

const emptyForm = (t?: BackupTarget): FormState => ({
  name: t?.name || 'garage-default',
  type: t?.type || 'garage',
  endpoint: t?.endpoint || '',
  bucket: t?.bucket || '',
  region: t?.region || 'garage',
  access_key: '',
  secret_key: '',
})

/** Edit-in-place panel for the S3 target dumps write to — surfaced right where
 * the "S3 storage not ready" banner appears, so fixing it doesn't require
 * leaving the Database Dumps page. Credential fields are write-only: left
 * blank, an edit keeps whatever is already stored. */
const StorageTargetPanel = ({
  targets,
  s3Ready,
  onSaved,
  flash,
}: StorageTargetPanelProps) => {
  const defaultTarget = targets.find((t) => t.is_default) || targets[0]
  const [open, setOpen] = useState(!s3Ready)
  const [form, setForm] = useState<FormState>(emptyForm(defaultTarget))
  const [busy, setBusy] = useState(false)

  const startEdit = () => {
    setForm(emptyForm(defaultTarget))
    setOpen(true)
  }

  const handleSave = async () => {
    if (!form.endpoint.trim() || !form.bucket.trim()) {
      flash('error', 'Endpoint and bucket are required')
      return
    }
    setBusy(true)
    try {
      const payload: Record<string, unknown> = {
        name: form.name.trim() || 'garage-default',
        type: form.type,
        endpoint: form.endpoint.trim(),
        bucket: form.bucket.trim(),
        region: form.region.trim() || 'garage',
        is_default: true,
      }
      if (form.access_key.trim()) payload.access_key = form.access_key.trim()
      if (form.secret_key.trim()) payload.secret_key = form.secret_key.trim()

      if (defaultTarget) {
        await updateBackupTarget(defaultTarget.id, payload)
      } else {
        await createBackupTarget(payload)
      }
      flash('success', 'Storage target saved')
      setForm((f) => ({ ...f, access_key: '', secret_key: '' }))
      await onSaved()
    } catch (err) {
      flash('error', getErrorMessage(err, 'Failed to save storage target'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="bk-panel">
      <div className="bk-panel-header-row">
        <h2 className="bk-h2">S3 connection</h2>
        {!open && (
          <button type="button" className="btn-link" onClick={startEdit}>
            {defaultTarget ? 'Edit' : 'Configure'}
          </button>
        )}
      </div>

      {!open && defaultTarget && (
        <div className="bk-muted">
          <span className="bk-mono">{defaultTarget.endpoint}</span> · bucket{' '}
          <strong>{defaultTarget.bucket}</strong> · region{' '}
          {defaultTarget.region || 'garage'}
        </div>
      )}
      {!open && !defaultTarget && (
        <div className="bk-muted">
          No storage target configured yet — dumps have nowhere to write.
        </div>
      )}

      {open && (
        <div className="bk-form-grid">
          <input
            className="bk-input"
            placeholder="name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="endpoint (e.g. http://garage.platform.svc:3900)"
            value={form.endpoint}
            onChange={(e) => setForm({ ...form, endpoint: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="bucket"
            value={form.bucket}
            onChange={(e) => setForm({ ...form, bucket: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder="region"
            value={form.region}
            onChange={(e) => setForm({ ...form, region: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder={
              defaultTarget
                ? 'access key (leave blank to keep current)'
                : 'access key'
            }
            value={form.access_key}
            onChange={(e) => setForm({ ...form, access_key: e.target.value })}
          />
          <input
            className="bk-input"
            placeholder={
              defaultTarget
                ? 'secret key (leave blank to keep current)'
                : 'secret key'
            }
            type="password"
            value={form.secret_key}
            onChange={(e) => setForm({ ...form, secret_key: e.target.value })}
          />
          <div className="bk-form-row">
            <button
              className="btn btn-primary"
              disabled={busy}
              onClick={handleSave}
            >
              {busy ? 'Saving…' : 'Save'}
            </button>
            {defaultTarget && (
              <button
                type="button"
                className="btn-link"
                onClick={() => setOpen(false)}
              >
                Cancel
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

export default StorageTargetPanel
