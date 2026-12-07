import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { Skill } from '@/types/domain'
import { listSkills } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { useAuth } from '@/auth/AuthContext'

type SourceFilter = 'all' | 'upload' | 'marketplace' | 'seed'
type AttachFilter = 'all' | 'attached' | 'unattached'

function SkillCardSkeleton() {
  return (
    <div className="skills-card" aria-hidden="true">
      <div className="skills-card-top">
        <div className="skel skel-logo" />
        <div className="skel skel-title" />
      </div>
      <div className="skel skel-line" />
      <div className="skel skel-line short" />
      <div className="skills-card-meta">
        <div className="skel skel-pill" />
      </div>
    </div>
  )
}

export default function InstalledSkills({
  onUpload,
  reloadKey = 0,
}: {
  onUpload: () => void
  reloadKey?: number
}) {
  const navigate = useNavigate()
  const { isAdmin } = useAuth()
  const [skills, setSkills] = useState<Skill[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all')
  const [attachFilter, setAttachFilter] = useState<AttachFilter>('all')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setSkills(await listSkills())
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load skills'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load, reloadKey])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return skills.filter((s) => {
      if (sourceFilter !== 'all' && s.source_type !== sourceFilter) return false
      if (attachFilter === 'attached' && s.attached_count === 0) return false
      if (attachFilter === 'unattached' && s.attached_count > 0) return false
      if (!q) return true
      return [s.name, s.description, ...(s.tags || [])].join(' ').toLowerCase().includes(q)
    })
  }, [skills, search, sourceFilter, attachFilter])

  const hasActiveFilters = !!search || sourceFilter !== 'all' || attachFilter !== 'all'
  const clearFilters = () => {
    setSearch('')
    setSourceFilter('all')
    setAttachFilter('all')
  }

  if (loading) {
    return (
      <div className="skills-grid">
        {Array.from({ length: 6 }, (_, i) => (
          <SkillCardSkeleton key={i} />
        ))}
      </div>
    )
  }

  if (error) {
    return (
      <div className="error-banner">
        <span>{error}</span>
        <button type="button" className="link-button" onClick={() => void load()}>
          Retry
        </button>
      </div>
    )
  }

  if (skills.length === 0) {
    return (
      <div className="skills-empty-state">
        <div className="skills-empty-icon">📘</div>
        <h3>No skills installed</h3>
        <p>
          Agent Skills are reusable procedures — a SKILL.md plus optional scripts and
          references — that you can attach to Open WebUI so a model loads them on demand.
        </p>
        {isAdmin ? (
          <div className="skills-empty-actions">
            <button type="button" className="primary-button" onClick={onUpload}>
              Upload a skill
            </button>
          </div>
        ) : (
          <p className="empty-state-hint">Ask an administrator to install one.</p>
        )}
      </div>
    )
  }

  return (
    <>
      <div className="skills-toolbar">
        <div className="skills-search-box">
          <input
            type="search"
            value={search}
            placeholder="Search skills…"
            aria-label="Search skills"
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <div className="skills-filter-group">
          <span className="skills-filter-label">Source</span>
          {(['all', 'upload', 'marketplace', 'seed'] as SourceFilter[]).map((f) => (
            <button
              key={f}
              type="button"
              className={`skills-filter-chip${sourceFilter === f ? ' active' : ''}`}
              onClick={() => setSourceFilter(f)}
            >
              {f === 'all' ? 'All' : f === 'upload' ? 'Uploaded' : f === 'seed' ? 'Bundled' : 'Marketplace'}
            </button>
          ))}
        </div>

        <div className="skills-filter-group">
          <span className="skills-filter-label">Use</span>
          {(['all', 'attached', 'unattached'] as AttachFilter[]).map((f) => (
            <button
              key={f}
              type="button"
              className={`skills-filter-chip${attachFilter === f ? ' active' : ''}`}
              onClick={() => setAttachFilter(f)}
            >
              {f === 'all' ? 'All' : f === 'attached' ? 'Attached' : 'Not attached'}
            </button>
          ))}
        </div>

        {hasActiveFilters && (
          <button type="button" className="skills-clear-filters" onClick={clearFilters}>
            Clear
          </button>
        )}
      </div>

      {filtered.length === 0 ? (
        <div className="skills-empty-state">
          <p>No skills match your filters.</p>
          <div className="skills-empty-actions">
            <button type="button" className="secondary-button" onClick={clearFilters}>
              Clear filters
            </button>
          </div>
        </div>
      ) : (
        <div className="skills-grid">
          {filtered.map((s) => (
            <button
              key={s.name}
              type="button"
              className="skills-card"
              onClick={() => navigate(`/skills/installed/${encodeURIComponent(s.name)}`)}
            >
              <div className="skills-card-top">
                <span className="skills-card-logo" aria-hidden="true">
                  {s.name.slice(0, 2)}
                </span>
                <span className="skills-card-title">{s.display_name || s.name}</span>
              </div>
              <p className="skills-card-desc">{s.description}</p>
              <div className="skills-card-meta">
                <span className="skills-version-mono">v{s.latest_version}</span>
                <span className={`skills-badge source-${s.source_type}`}>
                  {s.source_type === 'seed' ? 'bundled' : s.source_type}
                </span>
                {s.attached_count > 0 && (
                  <span className="skills-badge attached">
                    attached ×{s.attached_count}
                  </span>
                )}
                {(s.tags || []).slice(0, 2).map((t) => (
                  <span key={t} className="skills-badge">
                    {t}
                  </span>
                ))}
              </div>
            </button>
          ))}
        </div>
      )}
    </>
  )
}
