import { useRef, useState } from 'react'
import type { SkillPreview } from '@/types/domain'
import { previewSkillUpload } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import './SkillModals.css'

/**
 * Step 1 of the upload flow: pick a .tar.gz and stage it. The staged preview
 * is handed to ImportSkillModal, which is where the actual publish happens.
 */
export default function UploadSkillModal({
  onClose,
  onStaged,
}: {
  onClose: () => void
  onStaged: (preview: SkillPreview) => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const submit = async () => {
    if (!file) return
    setBusy(true)
    setError(null)
    try {
      onStaged(await previewSkillUpload(file))
    } catch (err) {
      setError(getErrorMessage(err, 'Could not read that bundle'))
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Upload a skill"
      >
        <div className="modal-card-header">
          <div>
            <h2>Upload a skill</h2>
            <p className="modal-subtitle">
              A .tar.gz containing a SKILL.md and any scripts, references or assets.
            </p>
          </div>
          <button type="button" className="modal-close-x" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="modal-card-body">
          {error && <div className="error-banner">{error}</div>}
          <div className="skills-form-row">
            <label htmlFor="skill-bundle">Bundle</label>
            <input
              id="skill-bundle"
              ref={inputRef}
              className="skills-file-input"
              type="file"
              accept=".tar.gz,.tgz,.tar,application/gzip,application/x-tar"
              onChange={(e) => {
                setFile(e.target.files?.[0] || null)
                setError(null)
              }}
            />
            <span className="skills-form-hint">
              The next screen shows the file tree and instructions for review before
              anything is installed.
            </span>
          </div>
        </div>

        <div className="modal-actions">
          <button type="button" className="secondary-button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="primary-button"
            onClick={submit}
            disabled={!file || busy}
          >
            {busy ? 'Reading…' : 'Review'}
          </button>
        </div>
      </div>
    </div>
  )
}
