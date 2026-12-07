import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  searchMcpRegistry,
  importMcpFromRegistry,
  type McpRegistryServer,
} from '../../../services/mcpApi'
import { getErrorMessage } from '@/utils/errors'
import './RegistryBrowser.css'

interface Props {
  onImported: () => void
}

const firstInstallableIndex = (server: McpRegistryServer): number =>
  server.options.findIndex((o) => o.installable)

// The MCP registry is an open, anyone-can-publish index; repository_url is untrusted
// input rendered as a clickable link. Reject non-http(s) schemes (e.g. javascript:)
// even though the backend already filters this, as defense in depth.
const isSafeHttpUrl = (url: string | null | undefined): url is string =>
  !!url && /^https?:\/\//i.test(url.trim())

const RegistryCardSkeleton = () => (
  <div className="mcp-card registry-card mcp-card-skeleton" aria-hidden="true">
    <div className="skel skel-title" style={{ width: '50%' }} />
    <div className="skel skel-line" style={{ width: '35%' }} />
    <div className="skel skel-line" style={{ width: '90%' }} />
    <div className="skel skel-line" style={{ width: '70%' }} />
    <div className="mcp-card-tags">
      <div className="skel skel-pill" />
      <div className="skel skel-pill" />
    </div>
  </div>
)

const RegistryBrowser = ({ onImported }: Props) => {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [servers, setServers] = useState<McpRegistryServer[]>([])
  const [nextCursor, setNextCursor] = useState<string | null | undefined>(
    undefined,
  )
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const search = useCallback(async (q: string, cursor?: string) => {
    try {
      setLoading(true)
      setError(null)
      const res = await searchMcpRegistry(q || undefined, cursor)
      setServers((prev) => (cursor ? [...prev, ...res.servers] : res.servers))
      setNextCursor(res.next_cursor ?? null)
    } catch (e) {
      setError(getErrorMessage(e, 'Failed to search the MCP registry'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    search('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const onQueryChange = (value: string) => {
    setQuery(value)
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => search(value), 300)
  }

  const handleImport = async (
    server: McpRegistryServer,
    autoInstall: boolean,
  ) => {
    const optionIndex = firstInstallableIndex(server)
    if (optionIndex < 0) return
    try {
      setBusy(server.server_name)
      const entry = await importMcpFromRegistry({
        server_name: server.server_name,
        option_index: optionIndex,
        auto_install: autoInstall,
      })
      onImported()
      navigate(`/categories/mcp/${entry.name}`)
    } catch (e) {
      setError(getErrorMessage(e, `Failed to import ${server.server_name}`))
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="registry-browser">
      <div className="mcp-search-box registry-search-box">
        <svg
          className="mcp-search-icon"
          viewBox="0 0 24 24"
          width="16"
          height="16"
          fill="none"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="1.8" />
          <path
            d="m20 20-3.5-3.5"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>
        <input
          type="search"
          placeholder="Search the MCP registry…"
          value={query}
          onChange={(ev) => onQueryChange(ev.target.value)}
        />
      </div>

      {error && (
        <div className="error-banner">
          {error} <button onClick={() => search(query)}>retry</button>
        </div>
      )}

      {loading && servers.length === 0 && (
        <div className="mcp-grid">
          {Array.from({ length: 4 }).map((_, i) => (
            <RegistryCardSkeleton key={i} />
          ))}
        </div>
      )}

      {!error && !loading && servers.length === 0 && (
        <div className="empty-state mcp-empty-state">
          <p>No servers found.</p>
          <span className="empty-state-hint">
            Try a different search term.
          </span>
        </div>
      )}

      {servers.length > 0 && (
        <div className="mcp-grid">
          {servers.map((s) => {
            const bestIndex = firstInstallableIndex(s)
            const installable = bestIndex >= 0
            return (
              <div key={s.server_name} className="mcp-card registry-card">
                <div className="mcp-card-top">
                  <div className="mcp-card-logo mcp-card-logo-fallback">
                    <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
                      <circle
                        cx="12"
                        cy="12"
                        r="9"
                        stroke="currentColor"
                        strokeWidth="1.5"
                      />
                      <path
                        d="M3 12h18M12 3c2.5 2.6 3.8 5.7 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.7-3.8-9S9.5 5.6 12 3Z"
                        stroke="currentColor"
                        strokeWidth="1.3"
                      />
                    </svg>
                  </div>
                  <div className="mcp-card-title">
                    <h3 title={s.suggested_name}>{s.suggested_name}</h3>
                    <span className="registry-card-source" title={s.server_name}>
                      {s.server_name}
                    </span>
                  </div>
                </div>

                {s.description && (
                  <p className="registry-card-desc">{s.description}</p>
                )}
                {isSafeHttpUrl(s.repository_url) && (
                  <a
                    className="registry-card-repo"
                    href={s.repository_url}
                    target="_blank"
                    rel="noreferrer"
                    onClick={(ev) => ev.stopPropagation()}
                  >
                    Repository
                    <span aria-hidden="true">↗</span>
                  </a>
                )}
                <div className="mcp-card-tags registry-options">
                  {s.options.map((o, idx) => (
                    <span
                      key={idx}
                      className={`tag registry-option-badge ${o.installable ? 'installable' : 'disabled'}`}
                      title={o.reason || undefined}
                    >
                      {o.source_type}
                      {o.transport ? `:${o.transport}` : ''}
                    </span>
                  ))}
                </div>
                <div className="registry-card-actions">
                  <button
                    className="primary-button"
                    disabled={!installable || busy === s.server_name}
                    title={
                      installable
                        ? undefined
                        : 'No installable option for this server'
                    }
                    onClick={() => handleImport(s, true)}
                  >
                    {busy === s.server_name ? 'Importing…' : 'Import & Install'}
                  </button>
                  <button
                    className="secondary-button"
                    disabled={!installable || busy === s.server_name}
                    onClick={() => handleImport(s, false)}
                  >
                    Import only
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {nextCursor && (
        <button
          className="secondary-button load-more-button"
          disabled={loading}
          onClick={() => search(query, nextCursor)}
        >
          {loading ? 'Loading…' : 'Load more'}
        </button>
      )}
    </div>
  )
}

export default RegistryBrowser
