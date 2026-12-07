import { useCallback, useEffect, useState } from 'react'
import type { SkillSource } from '@/types/domain'
import {
  createSkillSource,
  deleteSkillSource,
  listSkillSources,
  updateSkillSource,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import './SkillModals.css'

const REPO_URL_RE = /^https?:\/\/.+\/.+/

function AddSourceModal({
  onClose,
  onCreated,
}: {
  onClose: () => void
  onCreated: () => void
}) {
  const [form, setForm] = useState({
    name: '',
    repo_url: '',
    provider: 'github',
    ref: 'main',
    subdir: '',
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const valid = form.name.trim() && REPO_URL_RE.test(form.repo_url.trim())

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      await createSkillSource({
        name: form.name.trim(),
        repo_url: form.repo_url.trim(),
        provider: form.provider,
        ref: form.ref.trim() || 'main',
        subdir: form.subdir.trim() || null,
      })
      onCreated()
    } catch (err) {
      setError(getErrorMessage(err, 'Could not add that source'))
      setBusy(false)
    }
  }

  const field = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }))

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Add a marketplace source"
      >
        <div className="modal-card-header">
          <div>
            <h2>Add marketplace source</h2>
            <p className="modal-subtitle">
              A git repository containing skill directories, each with a SKILL.md.
            </p>
          </div>
          <button type="button" className="modal-close-x" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="modal-card-body">
          {error && <div className="error-banner">{error}</div>}

          <div className="skills-form-row">
            <label htmlFor="src-name">Name</label>
            <input id="src-name" type="text" value={form.name} onChange={field('name')} />
          </div>
          <div className="skills-form-row">
            <label htmlFor="src-url">Repository URL</label>
            <input
              id="src-url"
              type="url"
              placeholder="https://github.com/org/skills"
              value={form.repo_url}
              onChange={field('repo_url')}
            />
            {form.repo_url && !REPO_URL_RE.test(form.repo_url.trim()) && (
              <span className="skills-form-hint">Must be an https:// URL including owner/repo.</span>
            )}
          </div>
          <div className="skills-form-row">
            <label htmlFor="src-provider">Provider</label>
            <select id="src-provider" value={form.provider} onChange={field('provider')}>
              <option value="github">GitHub</option>
              <option value="gitea">Gitea / Forgejo</option>
              <option value="generic">Generic (Gitea-compatible archive API)</option>
            </select>
          </div>
          <div className="skills-form-row">
            <label htmlFor="src-ref">Branch or tag</label>
            <input id="src-ref" type="text" value={form.ref} onChange={field('ref')} />
          </div>
          <div className="skills-form-row">
            <label htmlFor="src-subdir">Subdirectory (optional)</label>
            <input
              id="src-subdir"
              type="text"
              placeholder="document-skills"
              value={form.subdir}
              onChange={field('subdir')}
            />
            <span className="skills-form-hint">
              Only scan this path in the repo. Leave blank to scan the whole tree.
            </span>
          </div>
        </div>

        <div className="modal-actions">
          <button type="button" className="secondary-button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="primary-button" onClick={submit} disabled={!valid || busy}>
            {busy ? 'Adding…' : 'Add source'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function SkillSourcesPanel() {
  const confirm = useConfirm()
  const [sources, setSources] = useState<SkillSource[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [busyId, setBusyId] = useState<number | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setSources(await listSkillSources())
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load sources'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const toggle = async (source: SkillSource) => {
    setBusyId(source.id)
    try {
      await updateSkillSource(source.id, { enabled: !source.enabled })
      await load()
    } catch (err) {
      setError(getErrorMessage(err, 'Could not update that source'))
    } finally {
      setBusyId(null)
    }
  }

  const remove = async (source: SkillSource) => {
    const ok = await confirm({
      title: `Remove ${source.name}?`,
      message:
        'Skills already imported from this source stay installed. Only the browse listing goes away.',
      confirmLabel: 'Remove',
      danger: true,
    })
    if (!ok) return
    setBusyId(source.id)
    try {
      await deleteSkillSource(source.id)
      await load()
    } catch (err) {
      setError(getErrorMessage(err, 'Could not remove that source'))
    } finally {
      setBusyId(null)
    }
  }

  if (loading) return <div className="skills-empty-state">Loading sources…</div>

  return (
    <>
      <div className="skills-toolbar">
        <button type="button" className="primary-button" onClick={() => setAdding(true)}>
          + Add source
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {sources.length === 0 ? (
        <div className="skills-empty-state">
          <div className="skills-empty-icon">📭</div>
          <h3>No marketplace sources configured</h3>
          <p>Add a git repo of Agent Skills to browse and import from it.</p>
        </div>
      ) : (
        <div className="skills-grid">
          {sources.map((s) => (
            <div className="skills-card" key={s.id}>
              <div className="skills-card-top">
                <span className="skills-card-logo" aria-hidden="true">
                  {s.name.slice(0, 2)}
                </span>
                <span className="skills-card-title">{s.name}</span>
              </div>
              <p className="skills-card-desc">{s.repo_url}</p>
              <div className="skills-card-meta">
                <span className="skills-badge">{s.provider}</span>
                <span className="skills-version-mono">{s.ref}</span>
                {s.subdir && <span className="skills-badge">/{s.subdir}</span>}
                {s.curated && <span className="skills-badge source-seed">curated</span>}
                <span className={`skills-badge${s.enabled ? ' attached' : ''}`}>
                  {s.enabled ? 'enabled' : 'disabled'}
                </span>
              </div>
              {s.last_error && <div className="error-banner">{s.last_error}</div>}
              <div className="skills-empty-actions">
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busyId === s.id}
                  onClick={() => void toggle(s)}
                >
                  {s.enabled ? 'Disable' : 'Enable'}
                </button>
                <button
                  type="button"
                  className="danger-button"
                  disabled={busyId === s.id || s.curated}
                  title={
                    s.curated
                      ? 'Curated sources are recreated at startup — disable it instead'
                      : undefined
                  }
                  onClick={() => void remove(s)}
                >
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {adding && (
        <AddSourceModal
          onClose={() => setAdding(false)}
          onCreated={() => {
            setAdding(false)
            void load()
          }}
        />
      )}
    </>
  )
}
