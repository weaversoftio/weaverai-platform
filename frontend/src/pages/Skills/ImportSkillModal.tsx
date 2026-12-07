import { useMemo, useState } from 'react'
import type { SkillPreview } from '@/types/domain'
import { importSkill } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import SkillMarkdown from './SkillMarkdown'
import './SkillModals.css'

/**
 * The governance gate. Importing a skill means an agent may later be told to
 * run its scripts, so nothing is published until an admin has seen the file
 * tree, the instructions, and the warnings. Shared by the upload and
 * marketplace flows so there is exactly one review UI.
 */
export default function ImportSkillModal({
  preview,
  onClose,
  onImported,
}: {
  preview: SkillPreview
  onClose: () => void
  onImported: (name: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const files = useMemo(
    () => preview.file_tree.filter((f) => !f.is_dir).sort((a, b) => a.path.localeCompare(b.path)),
    [preview.file_tree],
  )
  const scriptCount = files.filter((f) => f.path.startsWith('scripts/')).length

  const confirm = async () => {
    setBusy(true)
    setError(null)
    try {
      const detail = await importSkill({ staging_token: preview.staging_token })
      onImported(detail.name)
    } catch (err) {
      setError(getErrorMessage(err, 'Import failed'))
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card skills-modal-wide"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={`Review skill ${preview.name}`}
      >
        <div className="modal-card-header">
          <div>
            <h2>Review skill</h2>
            <p className="modal-subtitle">
              Nothing is installed until you confirm.
            </p>
          </div>
          <button type="button" className="modal-close-x" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="modal-card-body">
          <div className="skills-review-summary">
            <div>
              <span className="skills-review-name">{preview.name}</span>
              <span className="skills-version-mono"> v{preview.version}</span>
            </div>
            <span className="skills-version-mono">
              {files.length} file{files.length === 1 ? '' : 's'} ·{' '}
              {Math.max(1, Math.round(preview.total_bytes / 1024))} KB
            </span>
          </div>
          <p className="skills-review-desc">{preview.description}</p>

          {scriptCount > 0 && (
            <div className="skills-warn">
              <strong>
                This skill ships {scriptCount} executable script
                {scriptCount === 1 ? '' : 's'}.
              </strong>
              An agent that loads this skill can be instructed to run them. Read them
              in the Files list below before importing.
            </div>
          )}
          {preview.warnings.length > 0 && (
            <div className="skills-warn">
              <strong>Review notes</strong>
              <ul className="skills-warn-list">
                {preview.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </div>
          )}
          {error && <div className="error-banner">{error}</div>}

          <div className="skills-review-cols">
            <div className="skills-review-files">
              <h3>Files</h3>
              <ul className="skills-file-list">
                {files.map((f) => (
                  <li
                    key={f.path}
                    className={f.path.startsWith('scripts/') ? 'is-script' : undefined}
                  >
                    <code>{f.path}</code>
                    <span className="skills-version-mono">{f.size} B</span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="skills-review-doc">
              <h3>SKILL.md</h3>
              <SkillMarkdown source={preview.skill_md} />
              {preview.skill_md_truncated && (
                <p className="empty-state-hint">
                  Truncated for preview — the full file is stored on import.
                </p>
              )}
            </div>
          </div>
        </div>

        <div className="modal-actions">
          <button type="button" className="secondary-button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="primary-button" onClick={confirm} disabled={busy}>
            {busy ? 'Importing…' : 'Import skill'}
          </button>
        </div>
      </div>
    </div>
  )
}
