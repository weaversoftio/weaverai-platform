import { useEffect, useState } from 'react'
import { getReleaseNotes } from '../../services/api'
import { markVersionSeen } from '../../utils/releaseNotes'
import './ReleaseNotes.css'

interface ReleaseChange {
  type: string
  text: string
}

interface Release {
  version: string
  title: string
  date?: string
  highlights?: string[]
  changes?: ReleaseChange[]
}

const TYPE_LABELS: Record<string, string> = {
  added: 'New',
  changed: 'Changed',
  fixed: 'Fixed',
  removed: 'Removed',
}

function ReleaseNotesPage() {
  const [releases, setReleases] = useState<Release[]>([])
  const [currentVersion, setCurrentVersion] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        setLoading(true)
        setError(null)
        const data = await getReleaseNotes()
        if (cancelled) return
        setReleases(data.releases || [])
        setCurrentVersion(data.current_version || null)
        // Visiting the page counts as "seen" — clears the topbar badge.
        markVersionSeen(data.current_version)
      } catch (err) {
        if (!cancelled)
          setError(
            (err as any)?.response?.data?.detail ||
              (err as any)?.message ||
              'Failed to load release notes',
          )
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="page-container">
      <div className="page-header">
        <h1>Release Notes</h1>
        {currentVersion && (
          <span className="release-current-version">
            Current version: v{currentVersion}
          </span>
        )}
      </div>

      {loading ? (
        <div className="release-empty">Loading…</div>
      ) : error ? (
        <div className="error-message">
          <strong>Error:</strong> {error}
        </div>
      ) : releases.length === 0 ? (
        <div className="release-empty">No release notes available.</div>
      ) : (
        <div className="release-list">
          {releases.map((rel) => (
            <ReleaseCard key={rel.version} release={rel} />
          ))}
        </div>
      )}
    </div>
  )
}

export const ReleaseCard = ({ release }: { release: Release }) => (
  <section className="release-card">
    <div className="release-card-header">
      <span className="release-version-tag">v{release.version}</span>
      <h2 className="release-title">{release.title}</h2>
      {release.date && <span className="release-date">{release.date}</span>}
    </div>

    {release.highlights && release.highlights.length > 0 && (
      <ul className="release-highlights">
        {release.highlights.map((h, i) => (
          <li key={i}>{h}</li>
        ))}
      </ul>
    )}

    {release.changes && release.changes.length > 0 && (
      <ul className="release-changes">
        {release.changes.map((c, i) => (
          <li key={i}>
            <span className={`change-tag change-${c.type}`}>
              {TYPE_LABELS[c.type] || c.type}
            </span>
            <span className="change-text">{c.text}</span>
          </li>
        ))}
      </ul>
    )}
  </section>
)

export default ReleaseNotesPage
