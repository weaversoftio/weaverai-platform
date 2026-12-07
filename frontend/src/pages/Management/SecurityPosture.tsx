import React, { useCallback, useEffect, useId, useRef, useState } from 'react'
import axios from 'axios'
import {
  acceptPostureRisk,
  getConnectivityTest,
  getSecurityPosture,
  startConnectivityTest,
  unacceptPostureRisk,
  type ConnectivityResult,
  type ConnectivityRun,
  type EnforcementVerdict,
  type PostureArea,
  type PostureFinding,
  type PostureReport,
} from '../../services/api'
import { useConfirm } from '../../components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '../../utils/errors'
import './ManagementUsers.css'
import './ManagementSecurity.css'
import './SecurityPosture.css'

/** How often to check on a running connectivity test. */
export const NETPROBE_POLL_MS = 3000

const MAX_REASON = 300

const AREAS: { id: PostureArea; label: string }[] = [
  { id: 'permissions', label: 'Permissions' },
  { id: 'workloads', label: 'Workloads' },
  { id: 'exposure', label: 'Exposure' },
  { id: 'network', label: 'Network' },
]

const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const
type SevKey = (typeof SEVERITIES)[number]

const SEV_LABEL: Record<SevKey, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
}

const sevKey = (s: string | null | undefined): SevKey | 'unknown' => {
  const v = (s || '').toLowerCase()
  return (SEVERITIES as readonly string[]).includes(v)
    ? (v as SevKey)
    : 'unknown'
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

/** Backend timestamps are naive UTC — parse them as UTC. */
const parseServerDate = (iso: string | null | undefined): Date | null => {
  if (!iso) return null
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(iso)
  const d = new Date(hasZone ? iso : `${iso}Z`)
  return Number.isNaN(d.getTime()) ? null : d
}

const timeAgo = (iso: string | null | undefined): string => {
  const d = parseServerDate(iso)
  if (!d) return ''
  const min = Math.round((Date.now() - d.getTime()) / 60000)
  if (min < 1) return 'just now'
  if (min < 60) return `${min} min ago`
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`
  return `${Math.round(min / 1440)} d ago`
}

const resourceLabel = (f: PostureFinding) => {
  const { kind, namespace, name } = f.resource
  return `${kind} ${namespace ? `${namespace}/` : ''}${name}`
}

const matches = (f: PostureFinding, q: string) =>
  !q ||
  [
    f.title,
    f.detail,
    f.check,
    f.resource.kind,
    f.resource.namespace,
    f.resource.name,
  ].some((v) => (v || '').toLowerCase().includes(q))

const SevBadge = ({ severity }: { severity: string }) => {
  const key = sevKey(severity)
  return (
    <span className={`sec-sev sec-sev--${key}`}>
      {key === 'unknown' ? 'Unknown' : SEV_LABEL[key]}
    </span>
  )
}

// ---------------------------------------------------------------------------
// Finding row
// ---------------------------------------------------------------------------

const FindingItem = ({
  finding,
  onAccept,
  onUnaccept,
}: {
  finding: PostureFinding
  onAccept: (fingerprint: string, reason: string) => Promise<void>
  onUnaccept: (fingerprint: string) => Promise<void>
}) => {
  const [formOpen, setFormOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const mounted = useRef(true)
  const ids = useId()

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  useEffect(() => {
    if (formOpen) inputRef.current?.focus()
  }, [formOpen])

  const cancel = () => {
    setFormOpen(false)
    setReason('')
    setError(null)
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    const r = reason.trim()
    if (!r) return setError('Enter a reason.')
    setSubmitting(true)
    setError(null)
    try {
      await onAccept(finding.fingerprint, r)
      if (mounted.current) cancel()
    } catch (err) {
      if (mounted.current)
        setError(getErrorMessage(err, 'Could not accept this risk.'))
    } finally {
      if (mounted.current) setSubmitting(false)
    }
  }

  const unaccept = async () => {
    setSubmitting(true)
    setError(null)
    try {
      await onUnaccept(finding.fingerprint)
    } catch (err) {
      if (mounted.current)
        setError(getErrorMessage(err, 'Could not un-accept this risk.'))
    } finally {
      if (mounted.current) setSubmitting(false)
    }
  }

  return (
    <li className={`posture-item${finding.accepted ? ' is-accepted' : ''}`}>
      <div className="posture-item-row">
        <span className="posture-item-sev">
          <SevBadge severity={finding.severity} />
        </span>
        <div className="posture-item-main">
          <strong className="posture-title">{finding.title}</strong>
          <code className="sec-mono posture-resource" dir="ltr">
            {resourceLabel(finding)}
          </code>
          {finding.detail && (
            <p className="posture-line sec-muted">{finding.detail}</p>
          )}
          {finding.remediation && (
            <p className="posture-line sec-muted">{finding.remediation}</p>
          )}
          {finding.accepted && (
            <p className="posture-line posture-accepted-note">
              Accepted
              {finding.accepted_reason ? `: ${finding.accepted_reason}` : ''}
            </p>
          )}
        </div>
        <div className="posture-item-actions">
          {finding.accepted ? (
            <button
              type="button"
              className="mgmt-btn small"
              disabled={submitting}
              onClick={() => void unaccept()}
              aria-label={`Un-accept ${finding.title}`}
            >
              Un-accept
            </button>
          ) : (
            !formOpen && (
              <button
                type="button"
                className="mgmt-btn small"
                onClick={() => setFormOpen(true)}
                aria-label={`Accept risk: ${finding.title}`}
              >
                Accept risk…
              </button>
            )
          )}
        </div>
      </div>
      {error && !formOpen && (
        <div className="mgmt-status error posture-item-error" role="alert">
          {error}
        </div>
      )}
      {formOpen && !finding.accepted && (
        <form
          className="posture-form"
          onSubmit={submit}
          noValidate
          aria-label={`Accept risk: ${finding.title}`}
        >
          <label className="sec-small" htmlFor={`${ids}-reason`}>
            Why is this risk OK?
          </label>
          <div className="posture-form-controls">
            <input
              id={`${ids}-reason`}
              ref={inputRef}
              className="mgmt-users-input"
              value={reason}
              maxLength={MAX_REASON}
              placeholder="e.g. the platform needs this"
              onChange={(e) => setReason(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.stopPropagation()
                  cancel()
                }
              }}
            />
            <button
              type="submit"
              className="mgmt-btn primary small"
              disabled={submitting}
            >
              {submitting ? 'Saving…' : 'Accept'}
            </button>
            <button
              type="button"
              className="mgmt-btn small"
              onClick={cancel}
              disabled={submitting}
            >
              Cancel
            </button>
          </div>
          {error && (
            <div className="mgmt-status error" role="alert">
              {error}
            </div>
          )}
        </form>
      )}
    </li>
  )
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

const Findings = ({
  report,
  loading,
  includeSystem,
  onIncludeSystemChange,
  onAccept,
  onUnaccept,
}: {
  report: PostureReport
  loading: boolean
  includeSystem: boolean
  onIncludeSystemChange: (v: boolean) => void
  onAccept: (fingerprint: string, reason: string) => Promise<void>
  onUnaccept: (fingerprint: string) => Promise<void>
}) => {
  const [area, setArea] = useState<'' | PostureArea>('')
  const [severity, setSeverity] = useState<'' | SevKey>('')
  const [search, setSearch] = useState('')
  const [showAccepted, setShowAccepted] = useState(false)

  const all = report.findings ?? []
  const open = all.filter((f) => !f.accepted)
  const acceptedCount = all.length - open.length
  const q = search.trim().toLowerCase()
  const visible = all.filter(
    (f) =>
      (showAccepted || !f.accepted) &&
      (!area || f.area === area) &&
      (!severity || sevKey(f.severity) === severity) &&
      matches(f, q),
  )
  const totalOpen = AREAS.reduce((n, a) => n + (report.areas?.[a.id] ?? 0), 0)

  const sevFilters: { id: '' | SevKey; label: string }[] = [
    { id: '', label: 'All' },
    ...SEVERITIES.map((s) => ({ id: s, label: SEV_LABEL[s] })),
  ]

  return (
    <div className="posture-findings">
      <div className="posture-areas" role="group" aria-label="Filter by area">
        <button
          type="button"
          className={`posture-area${area === '' ? ' active' : ''}`}
          aria-pressed={area === ''}
          onClick={() => setArea('')}
        >
          All <span className="posture-area-count">{totalOpen}</span>
        </button>
        {AREAS.map((a) => (
          <button
            key={a.id}
            type="button"
            className={`posture-area${area === a.id ? ' active' : ''}`}
            aria-pressed={area === a.id}
            onClick={() => setArea(area === a.id ? '' : a.id)}
          >
            {a.label}{' '}
            <span className="posture-area-count">
              {report.areas?.[a.id] ?? 0}
            </span>
          </button>
        ))}
      </div>

      <div className="sec-toolbar">
        <div
          className="sec-segmented"
          role="group"
          aria-label="Filter by severity"
        >
          {sevFilters.map((f) => (
            <button
              key={f.id || 'all'}
              type="button"
              className={severity === f.id ? 'active' : ''}
              aria-pressed={severity === f.id}
              onClick={() => setSeverity(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
        <input
          type="search"
          className="mgmt-users-input sec-search"
          placeholder="Search findings"
          aria-label="Search findings"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <label className="sec-toggle">
          <input
            type="checkbox"
            checked={includeSystem}
            onChange={(e) => onIncludeSystemChange(e.target.checked)}
          />
          Include system namespaces
        </label>
        <label className="sec-toggle">
          <input
            type="checkbox"
            checked={showAccepted}
            onChange={(e) => setShowAccepted(e.target.checked)}
          />
          Show accepted
          {acceptedCount > 0 ? ` (${acceptedCount})` : ''}
        </label>
      </div>

      {open.length === 0 && !showAccepted ? (
        <div className="sec-empty">
          <p>No problems found.</p>
          {acceptedCount > 0 && (
            <p className="sec-muted sec-small">
              {plural(acceptedCount, 'accepted risk')} hidden.
            </p>
          )}
        </div>
      ) : visible.length === 0 ? (
        <div className="sec-empty">
          <p>Nothing matches these filters.</p>
        </div>
      ) : (
        <ul className="posture-list" aria-busy={loading} aria-label="Findings">
          {visible.map((f) => (
            <FindingItem
              key={f.fingerprint}
              finding={f}
              onAccept={onAccept}
              onUnaccept={onUnaccept}
            />
          ))}
        </ul>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Network isolation test
// ---------------------------------------------------------------------------

const VERDICT_LABEL: Record<EnforcementVerdict, string> = {
  enforced: 'Enforced',
  not_enforced: 'NOT enforced',
  inconclusive: 'Inconclusive',
}

const RESULT_LABEL: Record<ConnectivityResult['verdict'], string> = {
  leak: 'Leak',
  ok: 'OK',
  blocked_unexpectedly: 'Not reachable',
}

const RESULT_HINT: Partial<Record<ConnectivityResult['verdict'], string>> = {
  leak: 'A policy should block this, but traffic got through.',
  blocked_unexpectedly: 'No policy blocks this; the port may just be closed.',
}

/** Leaks first; otherwise keep the backend order. */
const sortResults = (rows: ConnectivityResult[]) =>
  [...rows].sort(
    (a, b) => Number(b.verdict === 'leak') - Number(a.verdict === 'leak'),
  )

const ResultsTable = ({ rows }: { rows: ConnectivityResult[] }) => (
  <div className="posture-results-wrap">
    <table className="mgmt-users-table posture-results">
      <thead>
        <tr>
          <th>Target</th>
          <th>Expected</th>
          <th>Actual</th>
          <th>Verdict</th>
        </tr>
      </thead>
      <tbody>
        {sortResults(rows).map((r, i) => (
          <tr
            key={`${r.target}#${i}`}
            className={r.verdict === 'leak' ? 'is-leak' : undefined}
          >
            <td data-label="Target">
              <code className="sec-mono" dir="ltr">
                {r.target}
              </code>
            </td>
            <td data-label="Expected">
              {r.expected === 'blocked' ? 'Blocked' : 'Allowed'}
            </td>
            <td data-label="Actual">{r.reachable ? 'Reachable' : 'Blocked'}</td>
            <td data-label="Verdict">
              <span
                className={`posture-result posture-result--${r.verdict}`}
                title={RESULT_HINT[r.verdict]}
              >
                {RESULT_LABEL[r.verdict] || r.verdict}
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
)

const ConnectivityCard = ({ onFinished }: { onFinished: () => void }) => {
  const confirm = useConfirm()
  const headingId = useId()
  // undefined = still loading; null = never run.
  const [run, setRun] = useState<ConnectivityRun | null | undefined>(undefined)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const mounted = useRef(true)
  const wasRunning = useRef(false)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const loadRun = useCallback(async () => {
    try {
      const r = await getConnectivityTest()
      if (!mounted.current) return
      setRun(r)
      setError(null)
    } catch (err) {
      if (!mounted.current) return
      setRun((prev) => (prev === undefined ? null : prev))
      setError(getErrorMessage(err, 'Could not load the last test.'))
    }
  }, [])

  useEffect(() => {
    void loadRun()
  }, [loadRun])

  const running = run?.status === 'running'

  // Poll while running; the cleanup stops it when done or on unmount.
  useEffect(() => {
    if (!running) return
    const t = window.setInterval(() => void loadRun(), NETPROBE_POLL_MS)
    return () => window.clearInterval(t)
  }, [running, loadRun])

  // A run just finished: reload the findings (it can add new ones).
  useEffect(() => {
    if (running) wasRunning.current = true
    else if (wasRunning.current) {
      wasRunning.current = false
      onFinished()
    }
  }, [running, onFinished])

  const handleRun = async () => {
    const ok = await confirm({
      title: 'Run connectivity test?',
      message:
        'This creates two temporary namespaces and a test pod in the cluster, then deletes them. It takes a few minutes.',
      confirmLabel: 'Run test',
    })
    if (!ok) return
    setStarting(true)
    setError(null)
    setNotice(null)
    try {
      const { run_id } = await startConnectivityTest()
      if (!mounted.current) return
      setRun({
        id: run_id,
        status: 'running',
        started_at: new Date().toISOString(),
        finished_at: null,
        error: null,
        enforcement: null,
        results: [],
      })
      void loadRun()
    } catch (err) {
      if (!mounted.current) return
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setNotice('A test is already running.')
        void loadRun()
      } else {
        setError(getErrorMessage(err, 'Could not start the test.'))
      }
    } finally {
      if (mounted.current) setStarting(false)
    }
  }

  const results = run?.results ?? []
  const leaks = results.filter((r) => r.verdict === 'leak').length
  const verdict = run?.enforcement?.verdict

  return (
    <section className="sec-card posture-net" aria-labelledby={headingId}>
      <div className="posture-net-head">
        <div className="posture-net-intro">
          <h4 id={headingId}>Network isolation test</h4>
          <p className="sec-muted sec-small">
            Creates two temporary namespaces and a test pod, checks that
            NetworkPolicies really block traffic, then deletes everything.
          </p>
        </div>
        <button
          type="button"
          className="mgmt-btn primary small"
          disabled={running || starting || run === undefined}
          onClick={() => void handleRun()}
        >
          Run connectivity test
        </button>
      </div>

      {notice && (
        <div className="mgmt-status success" role="status">
          {notice}
        </div>
      )}
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}

      {run === undefined ? (
        <div className="mgmt-loading">Loading…</div>
      ) : run === null ? (
        <p className="sec-muted sec-small">Not run yet.</p>
      ) : running ? (
        <p className="posture-running" role="status">
          <span className="sec-spinner" aria-hidden="true" />
          Running… this takes a few minutes.
        </p>
      ) : (
        <>
          <p className="sec-muted sec-small">
            Last run {timeAgo(run.finished_at || run.started_at) || '—'}
            {results.length > 0 &&
              ` · ${plural(results.length, 'service')} checked · ${plural(
                leaks,
                'leak',
              )}`}
          </p>
          {run.status === 'failed' && (
            <div className="mgmt-status error" role="alert">
              The test failed{run.error ? `: ${run.error}` : '.'}
            </div>
          )}
          {verdict && (
            <div
              className={`posture-verdict posture-verdict--${verdict}`}
              role="status"
            >
              <strong>{VERDICT_LABEL[verdict] || verdict}</strong>
              {run.enforcement?.detail && (
                <span className="posture-verdict-detail">
                  {run.enforcement.detail}
                </span>
              )}
            </div>
          )}
          {results.length > 0 && <ResultsTable rows={results} />}
        </>
      )}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Tab
// ---------------------------------------------------------------------------

/**
 * Security → Kubernetes: RBAC, workload, exposure and NetworkPolicy findings,
 * plus a manual test that checks the CNI really enforces policies. Admin-only
 * (the backend router enforces require_admin).
 */
const SecurityPosture = () => {
  const [includeSystem, setIncludeSystem] = useState(false)
  const [report, setReport] = useState<PostureReport | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [noCluster, setNoCluster] = useState(false)
  const mounted = useRef(true)
  const seq = useRef(0)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const load = useCallback(async () => {
    const mine = ++seq.current
    setLoading(true)
    try {
      const r = await getSecurityPosture(includeSystem)
      if (mine !== seq.current || !mounted.current) return
      setReport(r)
      setNoCluster(!r.cluster_connected)
      setLoadError(null)
    } catch (err) {
      if (mine !== seq.current || !mounted.current) return
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setNoCluster(true)
        setLoadError(null)
      } else {
        setLoadError(getErrorMessage(err, 'Could not load the findings.'))
      }
    } finally {
      if (mine === seq.current && mounted.current) setLoading(false)
    }
  }, [includeSystem])

  useEffect(() => {
    void load()
  }, [load])

  const reload = useCallback(() => void load(), [load])

  const handleAccept = async (fingerprint: string, reason: string) => {
    await acceptPostureRisk(fingerprint, reason)
    await load()
  }

  const handleUnaccept = async (fingerprint: string) => {
    await unacceptPostureRisk(fingerprint)
    await load()
  }

  if (noCluster) {
    return (
      <div className="sec-root posture">
        <div className="sec-empty">
          <p>Connect a cluster to check its permissions and isolation.</p>
        </div>
      </div>
    )
  }

  const summary = report?.summary

  return (
    <div className="sec-root posture">
      {loadError && (
        <div className="mgmt-status error posture-error" role="alert">
          <span>{loadError}</span>
          <button
            type="button"
            className="mgmt-btn small"
            onClick={reload}
            disabled={loading}
          >
            Retry
          </button>
        </div>
      )}

      {report === null ? (
        loading ? (
          <div className="mgmt-loading">Loading…</div>
        ) : null
      ) : (
        <>
          <div className="sec-strip" aria-label="Summary">
            {SEVERITIES.map((s) => (
              <span key={s} className="sec-stat">
                <span className={`sec-dot sec-dot--${s}`} aria-hidden="true" />
                {SEV_LABEL[s]} <strong>{summary?.[s] ?? 0}</strong>
              </span>
            ))}
            {(summary?.accepted ?? 0) > 0 && (
              <span className="sec-stat sec-muted">
                {summary?.accepted} accepted
              </span>
            )}
          </div>
          <Findings
            report={report}
            loading={loading}
            includeSystem={includeSystem}
            onIncludeSystemChange={setIncludeSystem}
            onAccept={handleAccept}
            onUnaccept={handleUnaccept}
          />
        </>
      )}

      <ConnectivityCard onFinished={reload} />
    </div>
  )
}

export default SecurityPosture
