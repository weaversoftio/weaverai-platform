import { useEffect, useState, useCallback, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { listMcp, getMcpInstalled, mcpLogoUrl } from '../../../services/mcpApi'
import { getErrorMessage } from '@/utils/errors'
import PublishMcpModal from './PublishMcpModal'
import RegistryBrowser from './RegistryBrowser'
import './McpCatalogList.css'

interface McpEntry {
  name: string
  kind?: string
  latest_version?: string
  public?: boolean
  tags?: string[]
  [key: string]: unknown
}

interface McpInstalled {
  entry_name: string
  status?: string
  version?: string
  upgrade_available?: boolean
  [key: string]: unknown
}

type KindFilter = 'all' | 'http' | 'stdio' | 'external'
type StatusFilter = 'all' | 'installed' | 'available'

const isAdmin = () => localStorage.getItem('weaverai_role') === 'admin'

const KIND_LABELS: Record<string, string> = {
  http: 'HTTP',
  stdio: 'Stdio',
  external: 'External',
}

const McpLogo = ({ name }: { name: string }) => {
  const [failed, setFailed] = useState(false)
  if (failed) {
    return (
      <div className="mcp-card-logo mcp-card-logo-fallback" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none">
          <path
            d="M8 3v3M16 3v3M6 8h12a2 2 0 0 1 2 2v3a8 8 0 0 1-8 8 8 8 0 0 1-8-8v-3a2 2 0 0 1 2-2Z"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M9 21h6"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
        </svg>
      </div>
    )
  }
  return (
    <div className="mcp-card-logo">
      <img src={mcpLogoUrl(name)} onError={() => setFailed(true)} alt="" />
    </div>
  )
}

const McpCardSkeleton = () => (
  <div className="mcp-card mcp-card-skeleton" aria-hidden="true">
    <div className="mcp-card-top">
      <div className="skel skel-logo" />
      <div className="skel skel-title" />
    </div>
    <div className="skel skel-line" style={{ width: '55%' }} />
    <div className="mcp-card-tags">
      <div className="skel skel-pill" />
      <div className="skel skel-pill" />
    </div>
  </div>
)

const McpCatalogList = () => {
  const navigate = useNavigate()
  const [entries, setEntries] = useState<McpEntry[]>([])
  const [installed, setInstalled] = useState<Record<string, McpInstalled>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [publishOpen, setPublishOpen] = useState(false)
  const [tab, setTab] = useState<'published' | 'registry'>('published')
  const [search, setSearch] = useState('')
  const [kindFilter, setKindFilter] = useState<KindFilter>('all')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const [cat, inst] = await Promise.all([listMcp(), getMcpInstalled()])
      setEntries(cat || [])
      const byName: Record<string, McpInstalled> = {}
      ;(inst || []).forEach((i: McpInstalled) => {
        byName[i.entry_name] = i
      })
      setInstalled(byName)
    } catch (e) {
      setError(getErrorMessage(e, 'Failed to load MCP catalog'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return entries.filter((e) => {
      if (kindFilter !== 'all' && e.kind !== kindFilter) return false
      const inst = installed[e.name]
      const isInstalled = !!inst && inst.status !== 'failed'
      if (statusFilter === 'installed' && !isInstalled) return false
      if (statusFilter === 'available' && isInstalled) return false
      if (!q) return true
      const haystack = [e.name, ...(e.tags || [])].join(' ').toLowerCase()
      return haystack.includes(q)
    })
  }, [entries, installed, search, kindFilter, statusFilter])

  const hasActiveFilters =
    search.trim() !== '' || kindFilter !== 'all' || statusFilter !== 'all'

  const clearFilters = () => {
    setSearch('')
    setKindFilter('all')
    setStatusFilter('all')
  }

  return (
    <div className="page-container overview-with-spacing mcp-catalog">
      <div className="page-header mcp-catalog-header">
        <div>
          <h1>MCP Store</h1>
          <p className="page-description">
            Publish, install, and connect Model Context Protocol servers for
            your agents.
          </p>
        </div>
        {isAdmin() && tab === 'published' && (
          <button
            className="primary-button"
            onClick={() => setPublishOpen(true)}
          >
            + Publish MCP
          </button>
        )}
      </div>

      {isAdmin() && (
        <div className="mcp-tab-bar">
          <button
            className={`mcp-tab ${tab === 'published' ? 'active' : ''}`}
            onClick={() => setTab('published')}
          >
            Published
            <span className="mcp-tab-count">{entries.length}</span>
          </button>
          <button
            className={`mcp-tab ${tab === 'registry' ? 'active' : ''}`}
            onClick={() => setTab('registry')}
          >
            Browse Public Registry
          </button>
        </div>
      )}

      <div className="page-content components-content">
        {tab === 'registry' ? (
          <RegistryBrowser onImported={load} />
        ) : (
          <div className="mcp-published-panel">
            {!loading && !error && entries.length > 0 && (
              <div className="mcp-toolbar">
                <div className="mcp-search-box">
                  <svg
                    className="mcp-search-icon"
                    viewBox="0 0 24 24"
                    width="16"
                    height="16"
                    fill="none"
                    aria-hidden="true"
                  >
                    <circle
                      cx="11"
                      cy="11"
                      r="7"
                      stroke="currentColor"
                      strokeWidth="1.8"
                    />
                    <path
                      d="m20 20-3.5-3.5"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                    />
                  </svg>
                  <input
                    type="search"
                    placeholder="Search by name or tag…"
                    value={search}
                    onChange={(ev) => setSearch(ev.target.value)}
                  />
                </div>
                <div
                  className="mcp-filter-group"
                  role="group"
                  aria-label="Filter by kind"
                >
                  {(['all', 'http', 'stdio', 'external'] as KindFilter[]).map(
                    (k) => (
                      <button
                        key={k}
                        className={`mcp-filter-chip ${kindFilter === k ? 'active' : ''}`}
                        onClick={() => setKindFilter(k)}
                      >
                        {k === 'all' ? 'All kinds' : KIND_LABELS[k]}
                      </button>
                    ),
                  )}
                </div>
                <div
                  className="mcp-filter-group"
                  role="group"
                  aria-label="Filter by status"
                >
                  {(
                    [
                      ['all', 'All'],
                      ['installed', 'Installed'],
                      ['available', 'Not installed'],
                    ] as [StatusFilter, string][]
                  ).map(([k, label]) => (
                    <button
                      key={k}
                      className={`mcp-filter-chip ${statusFilter === k ? 'active' : ''}`}
                      onClick={() => setStatusFilter(k)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {hasActiveFilters && (
                  <button className="mcp-clear-filters" onClick={clearFilters}>
                    Clear
                  </button>
                )}
              </div>
            )}

            {loading && (
              <div className="mcp-grid">
                {Array.from({ length: 6 }).map((_, i) => (
                  <McpCardSkeleton key={i} />
                ))}
              </div>
            )}

            {error && (
              <div className="error-banner">
                {error} <button onClick={load}>retry</button>
              </div>
            )}

            {!loading && !error && entries.length === 0 && (
              <div className="empty-state mcp-empty-state">
                <div className="mcp-empty-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="32" height="32" fill="none">
                    <path
                      d="M8 3v3M16 3v3M6 8h12a2 2 0 0 1 2 2v3a8 8 0 0 1-8 8 8 8 0 0 1-8-8v-3a2 2 0 0 1 2-2Z"
                      stroke="currentColor"
                      strokeWidth="1.4"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </div>
                <p>No MCP entries published yet.</p>
                {isAdmin() ? (
                  <button
                    className="primary-button"
                    onClick={() => setPublishOpen(true)}
                  >
                    Publish your first MCP server
                  </button>
                ) : (
                  <span className="empty-state-hint">
                    Ask an admin to publish one, or browse the public registry.
                  </span>
                )}
              </div>
            )}

            {!loading &&
              !error &&
              entries.length > 0 &&
              filtered.length === 0 && (
                <div className="empty-state mcp-empty-state">
                  <p>No servers match your filters.</p>
                  <button className="secondary-button" onClick={clearFilters}>
                    Clear filters
                  </button>
                </div>
              )}

            {!loading && !error && filtered.length > 0 && (
              <div className="mcp-grid">
                {filtered.map((e) => {
                  const inst = installed[e.name]
                  return (
                    <div
                      key={e.name}
                      className="mcp-card"
                      role="button"
                      tabIndex={0}
                      onClick={() => navigate(`/categories/mcp/${e.name}`)}
                      onKeyDown={(ev) => {
                        if (ev.key === 'Enter')
                          navigate(`/categories/mcp/${e.name}`)
                      }}
                    >
                      <div className="mcp-card-top">
                        <McpLogo name={e.name} />
                        <div className="mcp-card-title">
                          <h3 title={e.name}>{e.name}</h3>
                          <span className="version">v{e.latest_version}</span>
                        </div>
                        <span className={`kind-badge kind-${e.kind}`}>
                          {KIND_LABELS[e.kind || ''] || e.kind}
                        </span>
                      </div>

                      <div className="mcp-card-meta">
                        {inst?.status === 'installing' && (
                          <span className="status-badge status-installing">
                            Installing
                          </span>
                        )}
                        {inst?.status === 'ready' && (
                          <span className="status-badge status-installed">
                            Installed
                          </span>
                        )}
                        {inst?.status === 'failed' && (
                          <span className="status-badge status-failed">
                            Install failed
                          </span>
                        )}
                        {!inst && (
                          <span className="status-badge status-not-found">
                            Not installed
                          </span>
                        )}
                        {inst?.upgrade_available && (
                          <span className="status-badge status-pending">
                            Update available
                          </span>
                        )}
                        {e.public && (
                          <span className="public-pill">public</span>
                        )}
                      </div>

                      {!!(e.tags || []).length && (
                        <div className="mcp-card-tags">
                          {(e.tags || []).map((t) => (
                            <span key={t} className="tag">
                              {t}
                            </span>
                          ))}
                        </div>
                      )}

                      <span className="mcp-card-arrow" aria-hidden="true">
                        →
                      </span>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {publishOpen && (
        <PublishMcpModal
          onClose={() => setPublishOpen(false)}
          onPublished={() => {
            load()
          }}
        />
      )}
    </div>
  )
}

export default McpCatalogList
