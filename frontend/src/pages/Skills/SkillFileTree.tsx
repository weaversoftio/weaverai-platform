import { useEffect, useState } from 'react'
import type { SkillFileContent, SkillFileEntry } from '@/types/domain'
import { getSkillFile } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import SkillMarkdown from './SkillMarkdown'

/** Files an agent could be told to execute — worth calling out in the list. */
const isScript = (path: string) => path.startsWith('scripts/')

export default function SkillFileTree({
  skillName,
  version,
  files,
}: {
  skillName: string
  version?: string
  files: SkillFileEntry[]
}) {
  const entries = files
    .filter((f) => !f.is_dir)
    .sort((a, b) => a.path.localeCompare(b.path))

  const [selected, setSelected] = useState<string | null>(entries[0]?.path ?? null)
  const [content, setContent] = useState<SkillFileContent | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [raw, setRaw] = useState(false)

  useEffect(() => {
    if (!selected) return
    let cancelled = false
    setLoading(true)
    setError(null)
    getSkillFile(skillName, selected, version)
      .then((data) => {
        if (!cancelled) setContent(data)
      })
      .catch((err) => {
        if (!cancelled) setError(getErrorMessage(err, 'Could not read that file'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [skillName, selected, version])

  if (entries.length === 0) {
    return <div className="skills-empty-state">This version has no files.</div>
  }

  const isMarkdown = !!selected && selected.toLowerCase().endsWith('.md')

  return (
    <div className="skills-review-cols">
      <div className="skills-review-files">
        <h3>Files</h3>
        <ul className="skills-file-list">
          {entries.map((f) => (
            <li
              key={f.path}
              className={isScript(f.path) ? 'is-script' : undefined}
              style={{ cursor: 'pointer' }}
            >
              <button
                type="button"
                className="link-button"
                style={{ textAlign: 'left', flex: 1 }}
                onClick={() => setSelected(f.path)}
                aria-current={selected === f.path}
              >
                <code>{f.path}</code>
              </button>
              <span className="skills-version-mono">{f.size} B</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="skills-review-doc">
        <h3>
          {selected}
          {isMarkdown && (
            <button
              type="button"
              className="link-button"
              style={{ float: 'right' }}
              onClick={() => setRaw((r) => !r)}
            >
              {raw ? 'Rendered' : 'Raw'}
            </button>
          )}
        </h3>

        {loading && <p className="empty-state-hint">Loading…</p>}
        {error && <div className="error-banner">{error}</div>}

        {!loading && !error && content && (
          content.binary ? (
            <p className="empty-state-hint">
              Binary file ({content.size} bytes) — not shown.
            </p>
          ) : isMarkdown && !raw ? (
            <>
              <SkillMarkdown source={content.content} />
              {content.truncated && (
                <p className="empty-state-hint">Truncated — showing the first part only.</p>
              )}
            </>
          ) : (
            <>
              <pre className="skills-file-content">
                <code>{content.content}</code>
              </pre>
              {content.truncated && (
                <p className="empty-state-hint">Truncated — showing the first part only.</p>
              )}
            </>
          )
        )}
      </div>
    </div>
  )
}
