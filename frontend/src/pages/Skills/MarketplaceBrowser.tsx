import { useCallback, useEffect, useMemo, useState } from 'react'
import axios from 'axios'
import type {
  SkillMarketplaceEntry,
  SkillMarketplaceStatus,
  SkillPreview,
  SkillSource,
} from '@/types/domain'
import { browseSkillSource, listSkillSources, previewMarketplaceSkill } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { useAuth } from '@/auth/AuthContext'

/**
 * A failure to reach a backend-proxied marketplace surfaces as a gateway
 * status, not a browser network error — so both have to count as "offline",
 * otherwise an air-gapped install shows a raw 503 forever.
 */
function looksOffline(err: unknown): boolean {
  if (!axios.isAxiosError(err)) return false
  if (err.code === 'ERR_NETWORK' || err.code === 'ECONNABORTED') return true
  return [502, 503, 504].includes(err.response?.status ?? 0)
}

function OfflinePanel({ detail, onRetry }: { detail?: string | null; onRetry: () => void }) {
  return (
    <div className="skills-empty-state">
      <div className="skills-empty-icon">🔌</div>
      <h3>Marketplace unreachable</h3>
      <p>
        This deployment appears to be air-gapped or without egress to the skill source
        repositories.
      </p>
      {detail && <p className="empty-state-hint">{detail}</p>}
      <p className="empty-state-hint">
        You can still add skills by uploading a .tar.gz from the Installed tab.
      </p>
      <div className="skills-empty-actions">
        <button type="button" className="secondary-button" onClick={onRetry}>
          Retry
        </button>
      </div>
    </div>
  )
}

export default function MarketplaceBrowser({
  status,
  onStaged,
  onManageSources,
  onRefreshStatus,
}: {
  status: SkillMarketplaceStatus | null
  onStaged: (preview: SkillPreview) => void
  onManageSources: () => void
  onRefreshStatus: () => void
}) {
  const { isAdmin } = useAuth()
  const [sources, setSources] = useState<SkillSource[]>([])
  const [sourceId, setSourceId] = useState<number | null>(null)
  const [entries, setEntries] = useState<SkillMarketplaceEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [offline, setOffline] = useState(false)
  const [search, setSearch] = useState('')
  const [previewing, setPreviewing] = useState<string | null>(null)

  const loadSources = useCallback(async () => {
    try {
      const rows = (await listSkillSources()).filter((r) => r.enabled)
      setSources(rows)
      setSourceId((prev) => prev ?? rows[0]?.id ?? null)
      if (rows.length === 0) setLoading(false)
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load marketplace sources'))
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadSources()
  }, [loadSources])

  const loadEntries = useCallback(
    async (refresh = false) => {
      if (sourceId == null) return
      setLoading(true)
      setError(null)
      setOffline(false)
      try {
        setEntries(await browseSkillSource(sourceId, refresh))
      } catch (err) {
        if (looksOffline(err)) setOffline(true)
        else setError(getErrorMessage(err, 'Could not browse that repository'))
      } finally {
        setLoading(false)
      }
    },
    [sourceId],
  )

  useEffect(() => {
    void loadEntries()
  }, [loadEntries])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return entries
    return entries.filter((e) =>
      [e.name, e.description || '', e.path].join(' ').toLowerCase().includes(q),
    )
  }, [entries, search])

  const review = async (entry: SkillMarketplaceEntry) => {
    if (sourceId == null) return
    setPreviewing(entry.path)
    setError(null)
    try {
      onStaged(await previewMarketplaceSkill(sourceId, entry.path))
    } catch (err) {
      if (looksOffline(err)) setOffline(true)
      else setError(getErrorMessage(err, 'Could not fetch that skill'))
    } finally {
      setPreviewing(null)
    }
  }

  // Precedence matters: "nothing configured" is not the same problem as
  // "no egress", and telling the user the wrong one wastes their time.
  if (status && !status.enabled) {
    return (
      <div className="skills-empty-state">
        <div className="skills-empty-icon">🚫</div>
        <h3>Marketplace disabled</h3>
        <p>
          This deployment has the skills marketplace switched off. Uploading a .tar.gz
          from the Installed tab still works.
        </p>
      </div>
    )
  }

  if (sources.length === 0 && !loading) {
    return (
      <div className="skills-empty-state">
        <div className="skills-empty-icon">📭</div>
        <h3>No marketplace sources configured</h3>
        <p>Add a git repository of Agent Skills to browse and import from it.</p>
        {isAdmin && (
          <div className="skills-empty-actions">
            <button type="button" className="primary-button" onClick={onManageSources}>
              Manage sources
            </button>
          </div>
        )}
      </div>
    )
  }

  if (offline || (status && status.sources_count > 0 && !status.online && entries.length === 0)) {
    return (
      <OfflinePanel
        detail={status?.last_error}
        onRetry={() => {
          onRefreshStatus()
          void loadEntries(true)
        }}
      />
    )
  }

  return (
    <>
      <div className="skills-toolbar">
        <div className="skills-search-box">
          <input
            type="search"
            value={search}
            placeholder="Search the marketplace…"
            aria-label="Search the marketplace"
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        {sources.length > 1 && (
          <div className="skills-filter-group">
            <span className="skills-filter-label">Source</span>
            <select
              value={sourceId ?? ''}
              onChange={(e) => setSourceId(Number(e.target.value))}
              aria-label="Marketplace source"
            >
              {sources.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
        )}
        <button
          type="button"
          className="skills-clear-filters"
          onClick={() => void loadEntries(true)}
        >
          Refresh
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {loading ? (
        <div className="skills-grid">
          {Array.from({ length: 6 }, (_, i) => (
            <div className="skills-card" key={i} aria-hidden="true">
              <div className="skills-card-top">
                <div className="skel skel-logo" />
                <div className="skel skel-title" />
              </div>
              <div className="skel skel-line" />
              <div className="skel skel-line short" />
            </div>
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="skills-empty-state">
          <p>No skills found in this repository.</p>
        </div>
      ) : (
        <div className="skills-grid">
          {filtered.map((e) => (
            <div className="skills-card" key={`${e.source_id}:${e.path}`}>
              <div className="skills-card-top">
                <span className="skills-card-logo" aria-hidden="true">
                  {e.name.slice(0, 2)}
                </span>
                <span className="skills-card-title">{e.name}</span>
              </div>
              <p className="skills-card-desc">
                {e.description || e.reason || 'No description provided.'}
              </p>
              <div className="skills-card-meta">
                {e.version && <span className="skills-version-mono">v{e.version}</span>}
                <span className="skills-badge">{e.path}</span>
                {e.installed_version && (
                  <span className="skills-badge attached">
                    installed v{e.installed_version}
                  </span>
                )}
              </div>
              <div className="skills-empty-actions">
                <button
                  type="button"
                  className={e.installed_version ? 'secondary-button' : 'primary-button'}
                  disabled={!isAdmin || !e.installable || previewing === e.path}
                  title={
                    !isAdmin
                      ? 'Admin role required'
                      : !e.installable
                        ? e.reason || 'This entry cannot be imported'
                        : undefined
                  }
                  onClick={() => void review(e)}
                >
                  {previewing === e.path
                    ? 'Fetching…'
                    : e.installed_version
                      ? 'Review & update'
                      : 'Review & import'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  )
}
