import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  getMcp,
  getMcpVersions,
  getMcpAudit,
  installMcp,
  uninstallMcp,
  refreshMcpTools,
  deleteMcpVersion,
  mcpLogoUrl,
  createServiceToken,
} from '../../../services/mcpApi'
import { getErrorMessage } from '@/utils/errors'
import CopyButton from '@/components/CopyButton/CopyButton'
import { isReadOnlyRole } from '@/auth/roles'
import './McpEntryDetail.css'

const isAdmin = () => localStorage.getItem('weaverai_role') === 'admin'
const role = () => localStorage.getItem('weaverai_role') || 'viewer'

const KIND_LABELS: Record<string, string> = {
  http: 'HTTP',
  stdio: 'Stdio',
  external: 'External',
}

interface TabProps {
  active: boolean
  onClick: () => void
  children: React.ReactNode
}

const Tab = ({ active, onClick, children }: TabProps) => (
  <button className={`mcp-tab ${active ? 'active' : ''}`} onClick={onClick}>
    {children}
  </button>
)

const McpLogo = ({ name }: { name: string }) => {
  const [failed, setFailed] = useState(false)
  if (failed) {
    return (
      <div
        className="mcp-detail-logo mcp-detail-logo-fallback"
        aria-hidden="true"
      >
        <svg viewBox="0 0 24 24" width="26" height="26" fill="none">
          <path
            d="M8 3v3M16 3v3M6 8h12a2 2 0 0 1 2 2v3a8 8 0 0 1-8 8 8 8 0 0 1-8-8v-3a2 2 0 0 1 2-2Z"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </div>
    )
  }
  return (
    <div className="mcp-detail-logo">
      <img src={mcpLogoUrl(name)} onError={() => setFailed(true)} alt="" />
    </div>
  )
}

interface McpEntryDetailProps {
  name: string
}

interface Toast {
  msg: string
  kind: string
}

interface McpTool {
  tool_name: string
  description?: string
  schema?: unknown
}

const McpEntryDetail = ({ name }: McpEntryDetailProps) => {
  const navigate = useNavigate()
  const [tab, setTab] = useState('overview')
  const [entry, setEntry] = useState<any>(null)
  const [versions, setVersions] = useState<any[]>([])
  const [audit, setAudit] = useState<any[]>([])
  const [auditLoading, setAuditLoading] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<Toast | null>(null)
  const [connectionToken, setConnectionToken] = useState<string | null>(null)
  const [mintingToken, setMintingToken] = useState(false)
  const [client, setClient] = useState<ClientId>('claude')

  const load = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const [e, v] = await Promise.all([getMcp(name), getMcpVersions(name)])
      setEntry(e)
      setVersions(v)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load entry'))
    } finally {
      setLoading(false)
    }
  }, [name])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') navigate('/categories/mcp/overview')
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [navigate])

  // Image-kind installs run on the backend in the background — poll until it
  // leaves the transient "installing" state instead of a one-shot reload.
  useEffect(() => {
    if (entry?.install?.status !== 'installing') return
    const id = setInterval(load, 3000)
    return () => clearInterval(id)
  }, [entry?.install?.status, load])

  const loadAudit = useCallback(async () => {
    setAuditLoading(true)
    try {
      setAudit(await getMcpAudit(name))
    } catch {
      setAudit([])
    } finally {
      setAuditLoading(false)
    }
  }, [name])

  useEffect(() => {
    if (tab === 'audit') loadAudit()
  }, [tab, loadAudit])

  const flash = (msg: string, kind = 'info') => {
    setToast({ msg, kind })
    setTimeout(() => setToast(null), 3000)
  }

  // Service tokens are only ever shown in plaintext at creation — the backend
  // stores just a hash afterward — so the Connection tab's copy snippet can't
  // reuse an existing one. Mint a fresh one each time the tab is opened.
  useEffect(() => {
    if (tab !== 'connection' || !installed(entry) || !isAdmin()) return
    setMintingToken(true)
    createServiceToken(`mcp-${name}-connection`)
      .then((res) => setConnectionToken(res.token))
      .catch((err) =>
        flash(
          getErrorMessage(err, 'Failed to generate connection token'),
          'error',
        ),
      )
      .finally(() => setMintingToken(false))
  }, [tab, entry, name])

  const doAction = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await fn()
      flash(`${label} succeeded`, 'success')
      await load()
    } catch (err) {
      flash(getErrorMessage(err, `${label} failed`), 'error')
    } finally {
      setBusy(false)
    }
  }

  if (loading)
    return (
      <div className="page-container mcp-detail">
        <div className="mcp-detail-skeleton">
          <div className="skel skel-logo" />
          <div className="skel skel-title" style={{ width: 220 }} />
        </div>
      </div>
    )
  if (error)
    return (
      <div className="page-content">
        <div className="error-banner">{error}</div>
      </div>
    )
  if (!entry) return null

  const install = entry.install
  const proxyUrl = installed(entry) ? buildProxyUrl(name) : null
  const kind = entry.manifest?.kind || entry.kind

  return (
    <div className="page-container mcp-detail">
      <div className="page-header mcp-detail-header">
        <button
          className="back-link"
          onClick={() => navigate('/categories/mcp/overview')}
        >
          <span aria-hidden="true">←</span> MCP Store
        </button>

        <div className="mcp-detail-title-row">
          <McpLogo name={name} />
          <div className="mcp-detail-title-text">
            <h1>{name}</h1>
            <div className="mcp-detail-badges">
              <span className="version-mono">v{entry.latest_version}</span>
              {kind && (
                <span className={`kind-badge kind-${kind}`}>
                  {KIND_LABELS[kind] || kind}
                </span>
              )}
              {install?.status === 'installing' && (
                <span className="status-badge status-installing">
                  <span className="mini-spinner" /> Installing
                </span>
              )}
              {install?.status === 'ready' && (
                <span className="status-badge status-installed">Installed</span>
              )}
              {install?.status === 'failed' && (
                <span className="status-badge status-failed">
                  Install failed
                </span>
              )}
              {!install && (
                <span className="status-badge status-not-found">
                  Not installed
                </span>
              )}
            </div>
          </div>
        </div>
      </div>

      {install?.upgrade_available && (
        <div className="upgrade-banner">
          <span className="upgrade-banner-icon" aria-hidden="true">
            ⬆
          </span>
          <span>
            Upgrade available — installed v{install.version}, latest v
            {entry.latest_version}.
          </span>
          {isAdmin() && (
            <button
              className="primary-button upgrade-banner-button"
              disabled={busy}
              onClick={() => doAction('upgrade', () => installMcp(name))}
            >
              Upgrade now
            </button>
          )}
        </div>
      )}

      <div className="mcp-tabs">
        <Tab active={tab === 'overview'} onClick={() => setTab('overview')}>
          Overview
        </Tab>
        <Tab active={tab === 'tools'} onClick={() => setTab('tools')}>
          Tools{' '}
          <span className="mcp-tab-count">{(entry.tools || []).length}</span>
        </Tab>
        <Tab active={tab === 'connection'} onClick={() => setTab('connection')}>
          Connection
        </Tab>
        <Tab active={tab === 'audit'} onClick={() => setTab('audit')}>
          Audit
        </Tab>
      </div>

      {tab === 'overview' && (
        <div className="tab-content">
          {isAdmin() && (
            <div className="install-action-card">
              <div className="install-action-info">
                {!install && (
                  <>
                    <strong>Not installed</strong>
                    <span className="muted">
                      Install v{entry.latest_version} to start using this
                      server.
                    </span>
                  </>
                )}
                {install?.status === 'installing' && (
                  <>
                    <strong>Installing v{entry.latest_version}…</strong>
                    <div className="indeterminate-bar">
                      <div className="indeterminate-bar-fill" />
                    </div>
                  </>
                )}
                {install?.status === 'failed' && (
                  <>
                    <strong className="danger-text">Install failed</strong>
                    <span className="muted">
                      Check the audit tab or retry the install.
                    </span>
                  </>
                )}
                {install?.status === 'ready' && (
                  <>
                    <strong>Installed — v{install.version}</strong>
                    <span className="muted">
                      Namespace: <code>{install.namespace}</code>
                    </span>
                  </>
                )}
              </div>
              <div className="actions">
                {!install && (
                  <button
                    className="primary-button"
                    disabled={busy}
                    onClick={() => doAction('install', () => installMcp(name))}
                  >
                    Install latest
                  </button>
                )}
                {install?.status === 'failed' && (
                  <button
                    className="primary-button"
                    disabled={busy}
                    onClick={() =>
                      doAction('retry install', () => installMcp(name))
                    }
                  >
                    Retry install
                  </button>
                )}
                {install && install.status !== 'installing' && (
                  <button
                    disabled={busy}
                    className="danger-button"
                    onClick={() =>
                      doAction('uninstall', () => uninstallMcp(name))
                    }
                  >
                    Uninstall
                  </button>
                )}
              </div>
            </div>
          )}

          <div className="detail-section-head">
            <h3>Manifest</h3>
            <CopyButton text={JSON.stringify(entry.manifest, null, 2)} />
          </div>
          <pre className="manifest">
            {JSON.stringify(entry.manifest, null, 2)}
          </pre>

          <h3>Versions</h3>
          <ul className="versions-list">
            {versions.map((v) => (
              <li key={v.version}>
                <code>v{v.version}</code>
                <span className="muted">({v.kind})</span>
                {isAdmin() && (
                  <button
                    className="link-button danger"
                    disabled={busy}
                    onClick={() =>
                      doAction(`delete v${v.version}`, () =>
                        deleteMcpVersion(name, v.version),
                      )
                    }
                  >
                    delete
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === 'tools' && (
        <div className="tab-content">
          {isAdmin() && (
            <button
              className="secondary-button"
              disabled={busy}
              onClick={() =>
                doAction('refresh tools', () => refreshMcpTools(name))
              }
            >
              Refresh tool list
            </button>
          )}
          {(entry.tools || []).length === 0 && (
            <div className="empty-state mcp-empty-state">
              <p>No tools cached.</p>
              <span className="empty-state-hint">
                Install the server, then refresh the tool list.
              </span>
            </div>
          )}
          {(entry.tools || []).map((t: McpTool) => (
            <details key={t.tool_name} className="tool-row">
              <summary>
                <code>{t.tool_name}</code>
                <span className="tool-desc">{t.description}</span>
              </summary>
              <pre>{JSON.stringify(t.schema, null, 2)}</pre>
            </details>
          ))}
        </div>
      )}

      {tab === 'connection' && (
        <div className="tab-content">
          {!proxyUrl && (
            <div className="empty-state mcp-empty-state">
              <p>Install the entry to get a proxy URL.</p>
            </div>
          )}
          {proxyUrl && (
            <>
              <div className="detail-section-head">
                <h3>Proxy URL</h3>
                <CopyButton text={proxyUrl} />
              </div>
              <pre className="copyable">{proxyUrl}</pre>

              {isAdmin() && mintingToken && (
                <p className="muted">Generating a connection token…</p>
              )}
              {isAdmin() && !mintingToken && !connectionToken && (
                <p className="muted">
                  Couldn't generate a connection token — commands below have a
                  placeholder; see the error toast for details.
                </p>
              )}
              {isReadOnlyRole(role()) && (
                <div className="warn">
                  <span aria-hidden="true">⚠</span> Proxy access requires a
                  non-viewer token.
                </div>
              )}

              <h3 className="mcp-client-picker-label">Set up in</h3>
              <div className="mcp-client-tabs">
                {CLIENTS.map((c) => (
                  <button
                    key={c.id}
                    className={`mcp-client-tab ${client === c.id ? 'active' : ''}`}
                    onClick={() => setClient(c.id)}
                  >
                    {c.label}
                  </button>
                ))}
              </div>

              {(() => {
                const cfg = CLIENTS.find((c) => c.id === client)!
                const token = connectionToken || '<YOUR_WPAT>'
                const command = cfg.buildSetupCommand(name, proxyUrl, token)
                const snippet = cfg.buildSnippet(name, proxyUrl, token)
                return (
                  <>
                    <div className="detail-section-head">
                      <h3>Run this</h3>
                      <CopyButton text={command} />
                    </div>
                    <pre className="copyable">{command}</pre>
                    <p className="mcp-client-hint">
                      {cfg.id === 'claude'
                        ? 'Runs the claude CLI’s own merge — safe to re-run.'
                        : `Requires python3. Reads/merges/writes ${cfg.fileHint} in place — existing entries are preserved.`}
                    </p>

                    <details className="mcp-manual-fallback">
                      <summary>Or edit {cfg.fileHint} by hand</summary>
                      <div className="detail-section-head">
                        <h3>Config snippet</h3>
                        <CopyButton text={snippet} />
                      </div>
                      <pre className="copyable">{snippet}</pre>
                    </details>
                  </>
                )
              })()}
            </>
          )}
        </div>
      )}

      {tab === 'audit' && (
        <div className="tab-content">
          <button
            className="secondary-button"
            onClick={loadAudit}
            disabled={auditLoading}
          >
            {auditLoading ? 'Refreshing…' : 'Refresh'}
          </button>
          {!auditLoading && audit.length === 0 && (
            <div className="empty-state mcp-empty-state">
              <p>No audit rows.</p>
            </div>
          )}
          {audit.length > 0 && (
            <table className="audit-table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Caller</th>
                  <th>Tool</th>
                  <th>Status</th>
                  <th>Latency (ms)</th>
                </tr>
              </thead>
              <tbody>
                {audit.map((r, i) => (
                  <tr key={i}>
                    <td>{r.at}</td>
                    <td>{r.caller || '—'}</td>
                    <td>
                      <code>{r.tool || '—'}</code>
                    </td>
                    <td>
                      <span
                        className={`audit-status-pill ${
                          r.status_code && r.status_code < 400
                            ? 'ok'
                            : r.status_code
                              ? 'err'
                              : ''
                        }`}
                      >
                        {r.status_code ?? '—'}
                      </span>
                    </td>
                    <td>{r.latency_ms ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {toast && (
        <div className={`mcp-toast ${toast.kind}`}>
          <span className="mcp-toast-icon" aria-hidden="true">
            {toast.kind === 'success'
              ? '✓'
              : toast.kind === 'error'
                ? '✕'
                : 'ℹ'}
          </span>
          {toast.msg}
        </div>
      )}
    </div>
  )
}

function installed(
  entry: { install?: { status?: string } } | null | undefined,
) {
  return entry?.install?.status === 'ready'
}

function buildProxyUrl(name: string) {
  const origin = window.location.origin
  return `${origin}/api/mcp-proxy/${name}/`
}

// Base64-wrap python source instead of shell-quoting it directly — sidesteps
// all quoting issues with tokens/URLs that may contain special characters.
function pythonOneLiner(script: string) {
  const b64 = btoa(unescape(encodeURIComponent(script)))
  return `python3 -c "import base64;exec(base64.b64decode('${b64}'))"`
}

// POSIX single-quote escaping for values dropped straight into a shell one-liner.
function shq(value: string) {
  return `'${value.replace(/'/g, `'\\''`)}'`
}

type ClientId = 'claude' | 'cursor' | 'opencode' | 'codex'

interface ClientConfig {
  id: ClientId
  label: string
  fileHint: string
  buildSnippet: (name: string, url: string, token: string) => string
  buildSetupCommand: (name: string, url: string, token: string) => string
}

const CLIENTS: ClientConfig[] = [
  {
    id: 'claude',
    label: 'Claude Code',
    fileHint: 'Managed by the claude CLI (user-scope .claude.json)',
    buildSnippet: (name, url, token) =>
      JSON.stringify(
        {
          mcpServers: {
            [name]: {
              type: 'http',
              url,
              headers: { Authorization: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
    buildSetupCommand: (name, url, token) =>
      `claude mcp add --transport http ${shq(name)} ${shq(url)} --header ${shq(`Authorization: Bearer ${token}`)} --scope user`,
  },
  {
    id: 'cursor',
    label: 'Cursor',
    fileHint: '~/.cursor/mcp.json',
    buildSnippet: (name, url, token) =>
      JSON.stringify(
        {
          mcpServers: {
            [name]: { url, headers: { Authorization: `Bearer ${token}` } },
          },
        },
        null,
        2,
      ),
    buildSetupCommand: (name, url, token) =>
      pythonOneLiner(
        `
import json, os
p = os.path.expanduser("~/.cursor/mcp.json")
os.makedirs(os.path.dirname(p), exist_ok=True)
data = json.load(open(p)) if os.path.exists(p) else {}
data.setdefault("mcpServers", {})[${JSON.stringify(name)}] = {
    "url": ${JSON.stringify(url)},
    "headers": {"Authorization": ${JSON.stringify(`Bearer ${token}`)}},
}
json.dump(data, open(p, "w"), indent=2)
print("Added", ${JSON.stringify(name)}, "to", p)
`.trim(),
      ),
  },
  {
    id: 'opencode',
    label: 'opencode',
    fileHint: '~/.config/opencode/opencode.json',
    buildSnippet: (name, url, token) =>
      JSON.stringify(
        {
          mcp: {
            [name]: {
              type: 'remote',
              url,
              enabled: true,
              oauth: false,
              headers: { Authorization: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
    buildSetupCommand: (name, url, token) =>
      pythonOneLiner(
        `
import json, os
p = os.path.expanduser("~/.config/opencode/opencode.json")
os.makedirs(os.path.dirname(p), exist_ok=True)
data = json.load(open(p)) if os.path.exists(p) else {}
data.setdefault("mcp", {})[${JSON.stringify(name)}] = {
    "type": "remote",
    "url": ${JSON.stringify(url)},
    "enabled": True,
    "oauth": False,
    "headers": {"Authorization": ${JSON.stringify(`Bearer ${token}`)}},
}
json.dump(data, open(p, "w"), indent=2)
print("Added", ${JSON.stringify(name)}, "to", p)
`.trim(),
      ),
  },
  {
    id: 'codex',
    label: 'Codex CLI',
    fileHint: '~/.codex/config.toml',
    buildSnippet: (name, url, token) =>
      `[mcp_servers.${name}]\nurl = "${url}"\n\n[mcp_servers.${name}.http_headers]\nAuthorization = "Bearer ${token}"\n`,
    buildSetupCommand: (name, url, token) =>
      // json.dumps() doubles as a TOML basic-string quoter here — both formats
      // escape '"' and '\' the same way, which covers every character a
      // bearer token or proxy URL can contain.
      pythonOneLiner(
        `
import json, os, re
p = os.path.expanduser("~/.codex/config.toml")
os.makedirs(os.path.dirname(p), exist_ok=True)
text = open(p).read() if os.path.exists(p) else ""
name = ${JSON.stringify(name)}
url = ${JSON.stringify(url)}
auth = ${JSON.stringify(`Bearer ${token}`)}
section = (
    "[mcp_servers." + name + "]\\n"
    "url = " + json.dumps(url) + "\\n\\n"
    "[mcp_servers." + name + ".http_headers]\\n"
    "Authorization = " + json.dumps(auth) + "\\n"
)
pattern = re.compile(r'^\\[mcp_servers\\.' + re.escape(name) + r'(\\..*)?\\]\\n(?:(?!^\\[).*\\n?)*', re.M)
text = pattern.sub('', text).rstrip()
text = (text + "\\n\\n" if text else "") + section
open(p, "w").write(text)
print("Added", name, "to", p)
`.trim(),
      ),
  },
]

export default McpEntryDetail
