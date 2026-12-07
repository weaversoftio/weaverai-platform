import React, { useCallback, useEffect, useId, useRef, useState } from 'react'
import axios from 'axios'
import {
  SBOM_BUSY_STATUSES,
  deleteSbomDocument,
  exportSbomDocument,
  getSbomDocument,
  getSbomScanState,
  getSbomStatus,
  getSbomSummary,
  ignoreSbomSecret,
  importClusterSboms,
  listSbomDocuments,
  listSbomFixes,
  listSbomRegistryImages,
  listSbomSecrets,
  reanalyzeSbomDocument,
  runSbomScanNow,
  scanClusterConfig,
  scanSbomRegistryImages,
  unignoreSbomSecret,
  uploadSbom,
  uploadSecretReport,
  type SbomDocumentDetail,
  type SbomDocumentSummary,
  type SbomFixRow,
  type SbomRegistryImages,
  type SbomScanState,
  type SbomScannerStatus,
  type SbomSummary,
  type SecretRow,
} from '../../services/api'
import { useConfirm } from '../../components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '../../utils/errors'
import './ManagementUsers.css'
import './ManagementSecurity.css'
import SecurityPosture from './SecurityPosture'

/** How often to refresh while any SBOM is still being generated/analyzed. */
export const POLL_INTERVAL_MS = 3000
/** Idle check for a scheduled scan having started (or finished) in the background. */
export const SCAN_IDLE_POLL_MS = 60000

const MAX_UPLOAD_BYTES = 20 * 1024 * 1024
const MAX_SCAN_IMAGES = 50
const MAX_PRODUCT_CHIPS = 2

export const SEVERITIES = [
  'critical',
  'high',
  'medium',
  'low',
  'unknown',
] as const
export type SeverityKey = (typeof SEVERITIES)[number]

/** Severities offered in the filter and the summary strip. */
const MAIN_SEVERITIES = ['critical', 'high', 'medium', 'low'] as const

const SEVERITY_LABEL: Record<SeverityKey, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  unknown: 'Unknown',
}

/** Normalise backend severities (`CRITICAL`, GHSA `MODERATE`, …) to a key. */
export const severityKey = (s: string | null | undefined): SeverityKey => {
  const v = (s || '').trim().toLowerCase()
  if (v === 'moderate') return 'medium'
  return (SEVERITIES as readonly string[]).includes(v)
    ? (v as SeverityKey)
    : 'unknown'
}

const isBusy = (d: SbomDocumentSummary) => SBOM_BUSY_STATUSES.includes(d.status)

/** Backend timestamps are naive UTC (no offset) — parse them as UTC, not local. */
export const parseServerDate = (
  iso: string | null | undefined,
): Date | null => {
  if (!iso) return null
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(iso)
  const d = new Date(hasZone ? iso : `${iso}Z`)
  return Number.isNaN(d.getTime()) ? null : d
}

const formatDateTime = (iso: string | null | undefined): string => {
  if (!iso) return '—'
  const d = parseServerDate(iso)
  return d ? d.toLocaleString() : iso
}

/** "5 min ago" / "in 3 h" relative to now. */
export const formatRelative = (
  iso: string | null | undefined,
  now: number = Date.now(),
): string => {
  const d = parseServerDate(iso)
  if (!d) return ''
  const diffMin = Math.round((d.getTime() - now) / 60000)
  const abs = Math.abs(diffMin)
  const amount =
    abs < 1
      ? null
      : abs < 60
        ? `${abs} min`
        : abs < 48 * 60
          ? `${Math.round(abs / 60)} h`
          : `${Math.round(abs / 1440)} d`
  if (!amount) return diffMin <= 0 ? 'just now' : 'in under a minute'
  return diffMin < 0 ? `${amount} ago` : `in ${amount}`
}

/** "5 h 50 min" — a precise countdown for the next scheduled scan. */
const formatDuration = (ms: number): string => {
  const mins = Math.round(ms / 60000)
  if (mins < 1) return 'under a minute'
  if (mins < 60) return `${mins} min`
  if (mins < 48 * 60) {
    const h = Math.floor(mins / 60)
    const m = mins % 60
    return m ? `${h} h ${m} min` : `${h} h`
  }
  return `${Math.round(mins / 1440)} d`
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

const SOURCE_LABEL: Record<string, string> = {
  registry: 'Registry',
  cluster: 'Cluster',
  upload: 'Upload',
  'cluster-config': 'Cluster config',
}

const STATUS_LABEL: Record<string, string> = {
  pending: 'Queued',
  generating: 'Reading packages…',
  analyzing: 'Checking…',
  ready: 'Ready',
  error: 'Failed',
}

const productLabel = (p: { product: string; version: string }) =>
  p.version ? `${p.product} ${p.version}` : p.product

/** Tag part of a full image ref (`host/repo:tag`), or null. */
export const tagFromRef = (ref: string): string | null => {
  const slash = ref.lastIndexOf('/')
  const colon = ref.lastIndexOf(':')
  return colon > slash ? ref.slice(colon + 1) : null
}

// ---------------------------------------------------------------------------
// Small presentational pieces
// ---------------------------------------------------------------------------

export const SeverityBadge = ({ severity }: { severity: string }) => {
  const key = severityKey(severity)
  return (
    <span className={`sec-sev sec-sev--${key}`}>{SEVERITY_LABEL[key]}</span>
  )
}

const DocStatusBadge = ({ doc }: { doc: SbomDocumentSummary }) => (
  <span
    className={`sec-doc-status sec-doc-status--${doc.status}`}
    title={doc.status === 'error' ? doc.error || undefined : undefined}
  >
    {isBusy(doc) && <span className="sec-spinner" aria-hidden="true" />}
    {STATUS_LABEL[doc.status] || doc.status}
  </span>
)

const CountsCell = ({ counts }: { counts: SbomDocumentSummary['counts'] }) => {
  const parts = SEVERITIES.filter((s) => (counts?.[s] ?? 0) > 0)
  if (parts.length === 0) return <span className="sec-muted">None</span>
  return (
    <span className="sec-counts">
      {parts.map((s) => (
        <span
          key={s}
          className={`sec-sev sec-sev--${s} sec-sev--count`}
          title={`${counts[s]} ${SEVERITY_LABEL[s]}`}
        >
          {counts[s]} {SEVERITY_LABEL[s][0]}
        </span>
      ))}
    </span>
  )
}

interface ModalProps {
  title: string
  onClose: () => void
  children: React.ReactNode
  wide?: boolean
}

const Modal = ({ title, onClose, children, wide }: ModalProps) => {
  const titleId = useId()
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="mgmt-editor-overlay">
      <div
        className={`mgmt-editor-modal sec-modal${wide ? ' sec-modal--wide' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="mgmt-editor-header">
          <h3 id={titleId}>{title}</h3>
          <button
            type="button"
            className="mgmt-btn small"
            onClick={onClose}
            aria-label="Close"
          >
            Close
          </button>
        </div>
        <div className="mgmt-editor-body sec-modal-body">{children}</div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Scan bar + summary strip
// ---------------------------------------------------------------------------

export const ScanBar = ({
  scan,
  starting,
  onRunNow,
  now = Date.now(),
}: {
  scan: SbomScanState | null
  starting: boolean
  onRunNow: () => void
  now?: number
}) => {
  const running = scan?.status === 'running'
  const lastAt = scan?.finished_at ?? null
  const failed = !running && scan?.last_result === 'failed'
  const nextAt = parseServerDate(scan?.next_run_at)
  const newIssues = scan
    ? (scan.new_vulnerabilities || 0) +
      (scan.new_secrets || 0) +
      (scan.new_k8s_findings || 0)
    : 0

  let next = ''
  if (scan && !scan.schedule_enabled) next = 'Automatic scan is off'
  else if (scan && nextAt) {
    const ms = nextAt.getTime() - now
    next =
      ms > 0
        ? `Next automatic scan in ${formatDuration(ms)}`
        : 'Next automatic scan starts soon'
  }

  const errorText = running
    ? null
    : failed
      ? `Last scan failed${scan?.error ? `: ${scan.error}` : '.'}`
      : scan?.error || null

  return (
    <div className="sec-scanbar" role="group" aria-label="Vulnerability scan">
      {running ? (
        <span className="sec-scanbar-text" role="status">
          <span className="sec-spinner" aria-hidden="true" />
          <span>
            {`Scanning…${
              scan && scan.documents_total > 0
                ? ` ${scan.documents_done}/${scan.documents_total} products`
                : ''
            }`}
          </span>
        </span>
      ) : (
        <span className="sec-scanbar-text">
          <span>
            Last scan:{' '}
            {lastAt ? (
              <time dateTime={lastAt} title={formatDateTime(lastAt)}>
                {formatRelative(lastAt, now)}
              </time>
            ) : (
              'never'
            )}
          </span>
          {next && (
            <>
              <span className="sec-sep" aria-hidden="true">
                ·
              </span>
              <span
                title={
                  scan?.schedule_enabled && scan.next_run_at
                    ? formatDateTime(scan.next_run_at)
                    : undefined
                }
              >
                {next}
              </span>
            </>
          )}
          {scan && !failed && newIssues > 0 && (
            <span
              className="sec-pill sec-pill--warning"
              title="Vulnerabilities and leaked credentials found since the previous scan"
            >
              {plural(newIssues, 'new issue')}
            </span>
          )}
        </span>
      )}
      <button
        type="button"
        className="mgmt-btn primary small sec-scanbar-btn"
        onClick={onRunNow}
        disabled={running || starting || !scan}
      >
        Run scan now
      </button>
      {errorText && (
        <div className="sec-scanbar-error" role="alert">
          {errorText}
        </div>
      )}
    </div>
  )
}

const SummaryStrip = ({
  summary,
  toUpgrade,
}: {
  summary: SbomSummary | null
  toUpgrade: number | null
}) => (
  <div className="sec-strip" aria-label="Summary">
    {MAIN_SEVERITIES.map((s) => (
      <span key={s} className="sec-stat">
        <span className={`sec-dot sec-dot--${s}`} aria-hidden="true" />
        {SEVERITY_LABEL[s]}{' '}
        <strong>{summary?.vulnerabilities?.[s] ?? 0}</strong>
      </span>
    ))}
    {toUpgrade != null && (
      <span className="sec-stat sec-stat--fix">
        <strong>{toUpgrade}</strong> {toUpgrade === 1 ? 'package' : 'packages'}{' '}
        to upgrade
      </span>
    )}
    {summary && (
      <span
        className={`sec-stat sec-stat--secrets${
          (summary.secrets?.total ?? 0) > 0 ? ' is-alert' : ''
        }`}
      >
        <strong>{summary.secrets?.total ?? 0}</strong>{' '}
        {(summary.secrets?.total ?? 0) === 1
          ? 'leaked credential'
          : 'leaked credentials'}
      </span>
    )}
  </div>
)

// ---------------------------------------------------------------------------
// What to fix
// ---------------------------------------------------------------------------

const ProductChips = ({ products }: { products: SbomFixRow['products'] }) => {
  const list = products || []
  if (list.length === 0) return null
  const shown = list.slice(0, MAX_PRODUCT_CHIPS)
  const rest = list.slice(MAX_PRODUCT_CHIPS)
  return (
    <span className="sec-chips">
      {shown.map((p) => (
        <span className="sec-chip" key={p.id}>
          {productLabel(p)}
        </span>
      ))}
      {rest.length > 0 && (
        <span
          className="sec-chip sec-chip--more"
          title={rest.map(productLabel).join(', ')}
        >
          +{rest.length}
        </span>
      )}
    </span>
  )
}

const FixAction = ({ row }: { row: SbomFixRow }) => {
  const { fix, action } = row
  if (action === 'no_fix') {
    return (
      <span className="sec-action">
        <bdi className="sec-ver">{row.installed_version || '?'}</bdi>
        <span className="sec-sep" aria-hidden="true">
          ·
        </span>
        <span className="sec-nofix">No fix released yet</span>
      </span>
    )
  }
  const target = fix?.recommended_version || fix?.required_version || '?'
  const verified = action === 'upgrade'
  return (
    <span className="sec-action">
      <span className="sec-upgrade">
        <bdi className="sec-ver">{row.installed_version || '?'}</bdi>{' '}
        <span className="sec-arrow">→</span>{' '}
        <bdi className="sec-ver sec-ver--target">{target}</bdi>
      </span>
      {verified ? (
        <span
          className="sec-verified"
          title="Published, and has no known vulnerabilities"
        >
          ✓ Verified
        </span>
      ) : (
        <span
          className="sec-unverified"
          title={fix?.verification_note || 'Not checked against the registry'}
        >
          Not verified
        </span>
      )}
      {fix?.same_major === false && (
        <span
          className="sec-major"
          title="Crosses a major version, so expect breaking changes"
        >
          Major upgrade
        </span>
      )}
      {row.unfixed_count > 0 && (
        <span className="sec-unfixed">
          {plural(row.unfixed_count, 'issue')} still unfixed upstream
        </span>
      )}
    </span>
  )
}

const FixRowItem = ({
  row,
  expanded,
  onToggle,
}: {
  row: SbomFixRow
  expanded: boolean
  onToggle: () => void
}) => {
  const panelId = useId()
  const fixed = Math.max(0, row.issue_count - row.unfixed_count)
  return (
    <li className={`sec-fixrow${expanded ? ' is-open' : ''}`}>
      <button
        type="button"
        className="sec-fixrow-head"
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={onToggle}
      >
        <span className="sec-fixrow-sev">
          <SeverityBadge severity={row.worst_severity} />
        </span>
        <span className="sec-fixrow-pkg">
          <strong className="sec-pkgname">{row.package}</strong>
          {row.ecosystem && <span className="sec-eco">{row.ecosystem}</span>}
        </span>
        <span className="sec-fixrow-action">
          <FixAction row={row} />
        </span>
        <span className="sec-fixrow-meta">
          <span className="sec-fixrow-count">
            {row.action === 'no_fix'
              ? plural(row.issue_count, 'issue')
              : `Fixes ${plural(fixed, 'issue')}`}
          </span>
          <ProductChips products={row.products} />
        </span>
        <span className="sec-chevron" aria-hidden="true" />
      </button>
      <ul id={panelId} className="sec-issue-list" hidden={!expanded}>
        {expanded &&
          (row.issues || []).map((i) => {
            const aliases = (i.aliases || []).filter((a) => a && a !== i.id)
            return (
              <li key={i.id} className="sec-issue">
                <SeverityBadge severity={i.severity} />
                <span className="sec-issue-id">
                  {i.url ? (
                    <a href={i.url} target="_blank" rel="noopener noreferrer">
                      {i.id}
                    </a>
                  ) : (
                    i.id
                  )}
                </span>
                {aliases.length > 0 && (
                  <span className="sec-aliases">{aliases.join(', ')}</span>
                )}
                {i.summary && (
                  <span className="sec-issue-summary" title={i.summary}>
                    {i.summary}
                  </span>
                )}
              </li>
            )
          })}
      </ul>
    </li>
  )
}

const rowKey = (r: SbomFixRow) =>
  `${r.ecosystem}|${r.package}|${r.installed_version}`

interface FixListProps {
  documents: SbomDocumentSummary[]
  fixes: SbomFixRow[] | null
  loading: boolean
  error: string | null
  anyBusy: boolean
  productId: string
  onProductChange: (id: string) => void
  severity: '' | SeverityKey
  onSeverityChange: (s: '' | SeverityKey) => void
  search: string
  onSearchChange: (q: string) => void
  onAdd: () => void
}

const FixList = ({
  documents,
  fixes,
  loading,
  error,
  anyBusy,
  productId,
  onProductChange,
  severity,
  onSeverityChange,
  search,
  onSearchChange,
  onAdd,
}: FixListProps) => {
  const [open, setOpen] = useState<Record<string, boolean>>({})

  if (documents.length === 0) {
    return (
      <div className="sec-empty">
        <p>Add a product to start</p>
        <button type="button" className="mgmt-btn primary" onClick={onAdd}>
          Add product
        </button>
      </div>
    )
  }

  const q = search.trim().toLowerCase()
  const visible = (fixes ?? []).filter(
    (r) =>
      (!severity || severityKey(r.worst_severity) === severity) &&
      (!q || r.package.toLowerCase().includes(q)),
  )

  const filters: { id: '' | SeverityKey; label: string }[] = [
    { id: '', label: 'All' },
    ...MAIN_SEVERITIES.map((s) => ({ id: s, label: SEVERITY_LABEL[s] })),
  ]

  return (
    <div className="sec-fixes">
      <div className="sec-toolbar">
        <div
          className="sec-segmented"
          role="group"
          aria-label="Filter by severity"
        >
          {filters.map((f) => (
            <button
              key={f.id || 'all'}
              type="button"
              className={severity === f.id ? 'active' : ''}
              aria-pressed={severity === f.id}
              onClick={() => onSeverityChange(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
        <select
          className="mgmt-select sec-product-select"
          aria-label="Filter by product"
          value={productId}
          onChange={(e) => onProductChange(e.target.value)}
        >
          <option value="">All products</option>
          {documents.map((d) => (
            <option key={d.id} value={String(d.id)}>
              {productLabel(d)}
            </option>
          ))}
        </select>
        <input
          type="search"
          className="mgmt-users-input sec-search"
          placeholder="Search packages"
          aria-label="Search packages"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
      </div>

      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}

      {fixes === null ? (
        loading ? (
          <div className="mgmt-loading">Loading…</div>
        ) : null
      ) : fixes.length === 0 ? (
        <div className="sec-empty">
          <p>
            {anyBusy
              ? 'Still checking your products. Results will show up here.'
              : 'Nothing to fix — no known vulnerabilities.'}
          </p>
        </div>
      ) : visible.length === 0 ? (
        <div className="sec-empty">
          <p>Nothing matches these filters.</p>
        </div>
      ) : (
        <ul
          className="sec-fixlist"
          aria-busy={loading}
          aria-label="What to fix"
        >
          {visible.map((r) => {
            const k = rowKey(r)
            return (
              <FixRowItem
                key={k}
                row={r}
                expanded={!!open[k]}
                onToggle={() => setOpen((o) => ({ ...o, [k]: !o[k] }))}
              />
            )
          })}
        </ul>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Leaked credentials
// ---------------------------------------------------------------------------

const MAX_IGNORE_REASON = 300

/** "path/to/file:12" — or just the file when there is no line. */
const fileRef = (r: SecretRow): string | null =>
  r.file ? (r.line != null ? `${r.file}:${r.line}` : r.file) : null

const SecretRowItem = ({
  row,
  onIgnore,
  onUnignore,
}: {
  row: SecretRow
  onIgnore: (fingerprint: string, reason: string) => Promise<void>
  onUnignore: (fingerprint: string) => Promise<void>
}) => {
  const [formOpen, setFormOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const mountedRef = useRef(true)
  const ids = useId()

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (formOpen) inputRef.current?.focus()
  }, [formOpen])

  const file = fileRef(row)
  const showLocation = !!row.location && row.location !== row.file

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
      await onIgnore(row.fingerprint, r)
      if (mountedRef.current) cancel()
    } catch (err) {
      if (mountedRef.current)
        setError(getErrorMessage(err, 'Could not ignore this finding.'))
    } finally {
      if (mountedRef.current) setSubmitting(false)
    }
  }

  const unignore = async () => {
    setSubmitting(true)
    setError(null)
    try {
      await onUnignore(row.fingerprint)
    } catch (err) {
      if (mountedRef.current)
        setError(getErrorMessage(err, 'Could not un-ignore this finding.'))
    } finally {
      if (mountedRef.current) setSubmitting(false)
    }
  }

  return (
    <li className={`sec-secret${row.ignored ? ' is-ignored' : ''}`}>
      <div className="sec-secret-row">
        <span className="sec-secret-sev">
          <SeverityBadge severity={row.severity} />
        </span>
        <div className="sec-secret-main">
          <strong className="sec-secret-title">
            {row.title || row.rule_id}
          </strong>
          <div className="sec-secret-where">
            <ProductChips products={row.products} />
            {showLocation && (
              <bdi className="sec-secret-loc">{row.location}</bdi>
            )}
            {file && (
              <code className="sec-mono" dir="ltr">
                {file}
              </code>
            )}
          </div>
          <div className="sec-secret-value">
            <span className="sec-muted">Value</span>{' '}
            <code className="sec-mono sec-masked" dir="ltr">
              {row.masked}
            </code>
          </div>
          {row.remediation && (
            <p className="sec-secret-fix">{row.remediation}</p>
          )}
          {row.ignored && (
            <p className="sec-secret-ignored">
              Ignored{row.ignored_reason ? `: ${row.ignored_reason}` : ''}
            </p>
          )}
        </div>
        <div className="sec-secret-actions">
          {row.ignored ? (
            <button
              type="button"
              className="mgmt-btn small"
              disabled={submitting}
              onClick={() => void unignore()}
              aria-label={`Un-ignore ${row.title || row.rule_id}`}
            >
              Un-ignore
            </button>
          ) : (
            !formOpen && (
              <button
                type="button"
                className="mgmt-btn small"
                onClick={() => setFormOpen(true)}
                aria-label={`Ignore ${row.title || row.rule_id}`}
              >
                Ignore…
              </button>
            )
          )}
        </div>
      </div>
      {error && !formOpen && (
        <div className="mgmt-status error sec-secret-error" role="alert">
          {error}
        </div>
      )}
      {formOpen && !row.ignored && (
        <form
          className="sec-ignore-form"
          onSubmit={submit}
          noValidate
          aria-label={`Ignore ${row.title || row.rule_id}`}
        >
          <label className="sec-small" htmlFor={`${ids}-reason`}>
            Why is this safe to ignore?
          </label>
          <div className="sec-ignore-controls">
            <input
              id={`${ids}-reason`}
              ref={inputRef}
              className="mgmt-users-input"
              value={reason}
              maxLength={MAX_IGNORE_REASON}
              placeholder="e.g. test fixture"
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
              {submitting ? 'Ignoring…' : 'Ignore'}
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

/** Client-side search over everything except the (masked) value. */
const secretMatches = (r: SecretRow, q: string) =>
  !q ||
  [
    r.title,
    r.rule_id,
    r.category,
    r.location,
    r.file,
    ...(r.products || []).map(productLabel),
  ].some((v) => (v || '').toLowerCase().includes(q))

interface SecretListProps {
  documents: SbomDocumentSummary[]
  rows: SecretRow[] | null
  loading: boolean
  error: string | null
  productId: string
  onProductChange: (id: string) => void
  search: string
  onSearchChange: (q: string) => void
  showIgnored: boolean
  onShowIgnoredChange: (v: boolean) => void
  onIgnore: (fingerprint: string, reason: string) => Promise<void>
  onUnignore: (fingerprint: string) => Promise<void>
}

const SecretList = ({
  documents,
  rows,
  loading,
  error,
  productId,
  onProductChange,
  search,
  onSearchChange,
  showIgnored,
  onShowIgnoredChange,
  onIgnore,
  onUnignore,
}: SecretListProps) => {
  const q = search.trim().toLowerCase()
  const visible = (rows ?? []).filter((r) => secretMatches(r, q))

  return (
    <div className="sec-secrets">
      <div className="sec-toolbar">
        <select
          className="mgmt-select sec-product-select"
          aria-label="Filter credentials by product"
          value={productId}
          onChange={(e) => onProductChange(e.target.value)}
        >
          <option value="">All products</option>
          {documents.map((d) => (
            <option key={d.id} value={String(d.id)}>
              {productLabel(d)}
            </option>
          ))}
        </select>
        <input
          type="search"
          className="mgmt-users-input sec-search"
          placeholder="Search credentials"
          aria-label="Search credentials"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        <label className="sec-toggle">
          <input
            type="checkbox"
            checked={showIgnored}
            onChange={(e) => onShowIgnoredChange(e.target.checked)}
          />
          Show ignored
        </label>
      </div>

      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}

      {rows === null ? (
        loading ? (
          <div className="mgmt-loading">Loading…</div>
        ) : null
      ) : rows.length === 0 ? (
        <div className="sec-empty">
          <p>No leaked credentials found.</p>
          <p className="sec-muted sec-small">
            Images in the registry, cluster workloads and configuration, and
            uploaded reports.
          </p>
        </div>
      ) : visible.length === 0 ? (
        <div className="sec-empty">
          <p>Nothing matches these filters.</p>
        </div>
      ) : (
        <ul
          className="sec-secretlist"
          aria-busy={loading}
          aria-label="Leaked credentials"
        >
          {visible.map((r) => (
            <SecretRowItem
              key={r.fingerprint}
              row={r}
              onIgnore={onIgnore}
              onUnignore={onUnignore}
            />
          ))}
        </ul>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Products
// ---------------------------------------------------------------------------

interface MenuItem {
  label: string
  onSelect: () => void
  disabled?: boolean
  danger?: boolean
}

const RowMenu = ({ label, items }: { label: string; items: MenuItem[] }) => {
  const [open, setOpen] = useState(false)
  const wrap = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const menuId = useId()

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrap.current && !wrap.current.contains(e.target as Node))
        setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        trigger.current?.focus()
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    wrap.current
      ?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')
      ?.focus()
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const onMenuKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    e.preventDefault()
    const els = Array.from(
      e.currentTarget.querySelectorAll<HTMLButtonElement>(
        '[role="menuitem"]:not(:disabled)',
      ),
    )
    if (els.length === 0) return
    const i = els.indexOf(document.activeElement as HTMLButtonElement)
    const nextIndex =
      e.key === 'ArrowDown'
        ? (i + 1) % els.length
        : (i - 1 + els.length) % els.length
    els[nextIndex].focus()
  }

  return (
    <div className="sec-menu" ref={wrap}>
      <button
        ref={trigger}
        type="button"
        className="mgmt-btn small sec-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={label}
        title="More actions"
        onClick={() => setOpen((o) => !o)}
      >
        ⋯
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={label}
          className="sec-menu-list"
          onKeyDown={onMenuKey}
        >
          {items.map((it) => (
            <button
              key={it.label}
              type="button"
              role="menuitem"
              className={`sec-menu-item${it.danger ? ' danger' : ''}`}
              disabled={it.disabled}
              onClick={() => {
                setOpen(false)
                it.onSelect()
              }}
            >
              {it.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const PackagesModal = ({
  docId,
  onClose,
}: {
  docId: number
  onClose: () => void
}) => {
  const [doc, setDoc] = useState<SbomDocumentDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    getSbomDocument(docId)
      .then((d) => {
        if (!cancelled) setDoc(d)
      })
      .catch((err) => {
        if (!cancelled)
          setError(getErrorMessage(err, 'Could not load the packages.'))
      })
    return () => {
      cancelled = true
    }
  }, [docId])

  const components = doc?.components ?? []

  return (
    <Modal
      title={doc ? `Packages in ${productLabel(doc)}` : 'Packages'}
      onClose={onClose}
      wide
    >
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}
      {!doc && !error && <div className="mgmt-loading">Loading…</div>}
      {doc &&
        (components.length === 0 ? (
          <div className="mgmt-empty">No packages found.</div>
        ) : (
          <div className="mgmt-users-table-wrap">
            <table className="mgmt-users-table sec-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Version</th>
                  <th>Ecosystem</th>
                  <th>Licenses</th>
                </tr>
              </thead>
              <tbody>
                {components.map((c, i) => (
                  <tr key={c.purl || `${c.name}@${c.version}#${i}`}>
                    <td title={c.purl || undefined}>{c.name}</td>
                    <td>{c.version || '—'}</td>
                    <td>{c.ecosystem || '—'}</td>
                    <td>{(c.licenses || []).join(', ') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </Modal>
  )
}

const CredentialsCell = ({
  doc,
  onView,
}: {
  doc: SbomDocumentSummary
  onView: () => void
}) => {
  if (doc.secrets_status == null)
    return (
      <span className="sec-muted" title="Not scanned for credentials yet">
        —
      </span>
    )
  const n = doc.secret_count ?? 0
  if (n > 0)
    return (
      <button
        type="button"
        className="sec-cred-count"
        onClick={onView}
        aria-label={`View ${plural(n, 'leaked credential')} in ${productLabel(doc)}`}
      >
        {n}
      </button>
    )
  if (doc.secrets_status === 'error')
    return <span className="sec-muted">Scan failed</span>
  return <span className="sec-muted">None</span>
}

const Products = ({
  documents,
  onChanged,
  onError,
  onViewFixes,
  onViewSecrets,
  onAdd,
}: {
  documents: SbomDocumentSummary[]
  onChanged: () => void
  onError: (msg: string | null) => void
  onViewFixes: (id: number) => void
  onViewSecrets: (id: number) => void
  onAdd: () => void
}) => {
  const confirm = useConfirm()
  const [busyId, setBusyId] = useState<number | null>(null)
  const [viewing, setViewing] = useState<number | null>(null)

  const run = async (d: SbomDocumentSummary, fn: () => Promise<unknown>) => {
    setBusyId(d.id)
    onError(null)
    try {
      await fn()
      onChanged()
    } catch (err) {
      onError(getErrorMessage(err, 'Something went wrong. Please try again.'))
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (d: SbomDocumentSummary) => {
    const ok = await confirm({
      title: 'Delete product?',
      message: `${productLabel(d)} and its results will be removed. You can add it again later.`,
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    await run(d, () => deleteSbomDocument(d.id))
  }

  return (
    <div className="sec-products-panel">
      <div className="sec-panel-head">
        <span className="sec-muted">{plural(documents.length, 'product')}</span>
        <button type="button" className="mgmt-btn primary" onClick={onAdd}>
          Add product
        </button>
      </div>

      {documents.length === 0 ? (
        <div className="sec-empty">
          <p>No products yet.</p>
        </div>
      ) : (
        <div className="sec-products-card">
          <table className="mgmt-users-table sec-products">
            <thead>
              <tr>
                <th>Product</th>
                <th>Source</th>
                <th>Status</th>
                <th>Issues</th>
                <th>To upgrade</th>
                <th>Credentials</th>
                <th>Last checked</th>
                <th>
                  <span className="sec-visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {documents.map((d) => {
                const busy = busyId === d.id
                const label = productLabel(d)
                return (
                  <tr key={d.id}>
                    <td data-label="Product">
                      <span className="sec-product">{d.product}</span>
                      {d.version && (
                        <span className="sec-muted sec-product-version">
                          {d.version}
                        </span>
                      )}
                    </td>
                    <td data-label="Source">
                      <span className="sec-chip sec-chip--plain">
                        {SOURCE_LABEL[d.source] || d.source}
                      </span>
                    </td>
                    <td data-label="Status">
                      <DocStatusBadge doc={d} />
                    </td>
                    <td data-label="Issues">
                      <CountsCell counts={d.counts} />
                    </td>
                    <td data-label="To upgrade">
                      {d.fixable_count > 0 ? (
                        `${d.fixable_count} to upgrade`
                      ) : (
                        <span className="sec-muted">—</span>
                      )}
                    </td>
                    <td data-label="Credentials">
                      <CredentialsCell
                        doc={d}
                        onView={() => onViewSecrets(d.id)}
                      />
                    </td>
                    <td data-label="Last checked">
                      {d.analyzed_at ? (
                        <time
                          dateTime={d.analyzed_at}
                          title={formatDateTime(d.analyzed_at)}
                        >
                          {formatRelative(d.analyzed_at)}
                        </time>
                      ) : (
                        <span className="sec-muted">Never</span>
                      )}
                    </td>
                    <td className="sec-products-actions">
                      <div className="sec-actions">
                        <button
                          type="button"
                          className="mgmt-btn small"
                          onClick={() => onViewFixes(d.id)}
                          aria-label={`View fixes for ${label}`}
                        >
                          View fixes
                        </button>
                        <RowMenu
                          label={`More actions for ${label}`}
                          items={[
                            {
                              label: 'View packages',
                              onSelect: () => setViewing(d.id),
                            },
                            {
                              label: 'Export SBOM',
                              disabled: busy,
                              onSelect: () =>
                                void run(d, () =>
                                  exportSbomDocument(
                                    d.id,
                                    `${d.product || 'sbom'}-sbom.json`,
                                  ),
                                ),
                            },
                            {
                              label: 'Re-check',
                              disabled: busy || isBusy(d),
                              onSelect: () =>
                                void run(d, () => reanalyzeSbomDocument(d.id)),
                            },
                            {
                              label: 'Delete',
                              danger: true,
                              disabled: busy,
                              onSelect: () => void handleDelete(d),
                            },
                          ]}
                        />
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {viewing != null && (
        <PackagesModal docId={viewing} onClose={() => setViewing(null)} />
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Add product (modal)
// ---------------------------------------------------------------------------

const RegistryScan = ({
  status,
  onQueued,
}: {
  status: SbomScannerStatus | null
  onQueued: (msg: string) => void
}) => {
  const [data, setData] = useState<SbomRegistryImages | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Record<string, boolean>>({})
  const [tags, setTags] = useState<Record<string, string>>({})
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState('')

  useEffect(() => {
    let cancelled = false
    listSbomRegistryImages()
      .then((d) => {
        if (cancelled) return
        setData(d)
        const initial: Record<string, string> = {}
        for (const img of d.images) {
          const latest = tagFromRef(img.ref_latest || '')
          initial[img.repository] =
            latest && img.tags.includes(latest) ? latest : img.tags[0] || ''
        }
        setTags(initial)
      })
      .catch((err) => {
        if (!cancelled)
          setLoadError(getErrorMessage(err, 'Could not list registry images.'))
      })
    return () => {
      cancelled = true
    }
  }, [])

  const trivyMissing = status ? !status.trivy_available : false
  const host = data?.registry_host || status?.registry_host || ''
  const images = (data?.images ?? []).filter((i) =>
    i.repository.toLowerCase().includes(filter.trim().toLowerCase()),
  )
  const chosen = (data?.images ?? []).filter(
    (i) => selected[i.repository] && tags[i.repository],
  )
  const refs = chosen.map(
    (i) => `${host}/${i.repository}:${tags[i.repository]}`,
  )

  const submit = async () => {
    if (refs.length === 0) return
    if (refs.length > MAX_SCAN_IMAGES) {
      setError(`Pick at most ${MAX_SCAN_IMAGES} images at a time.`)
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const queued = await scanSbomRegistryImages(refs)
      setSelected({})
      const n = queued.length || refs.length
      onQueued(`Added ${plural(n, 'image')}. Checking now.`)
    } catch (err) {
      setError(getErrorMessage(err, 'Could not add the images.'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="sec-card">
      <h4>From the registry</h4>
      <p className="sec-muted sec-small">
        Pick images in {host ? <code>{host}</code> : 'the registry'}.
      </p>
      {trivyMissing && (
        <div className="sec-banner sec-banner--warning" role="status">
          Trivy isn't available on the platform, so this option is off.
        </div>
      )}
      {(loadError || data?.error) && (
        <div className="mgmt-status error" role="alert">
          {loadError || data?.error}
        </div>
      )}
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}
      {data === null && !loadError ? (
        <div className="mgmt-loading">Loading images…</div>
      ) : (
        <>
          {(data?.images.length ?? 0) > 0 && (
            <input
              type="search"
              className="mgmt-users-input sec-search"
              placeholder="Filter images"
              aria-label="Filter registry images"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          )}
          {data && data.images.length === 0 && !data.error && (
            <div className="mgmt-empty">No images in the registry.</div>
          )}
          {images.length > 0 && (
            <ul className="sec-image-list">
              {images.map((img) => (
                <li key={img.repository} className="sec-image-row">
                  <label className="sec-image-label">
                    <input
                      type="checkbox"
                      checked={!!selected[img.repository]}
                      disabled={trivyMissing || img.tags.length === 0}
                      onChange={(e) =>
                        setSelected((s) => ({
                          ...s,
                          [img.repository]: e.target.checked,
                        }))
                      }
                    />
                    <span className="sec-image-repo">{img.repository}</span>
                  </label>
                  <select
                    className="mgmt-select"
                    aria-label={`Tag for ${img.repository}`}
                    value={tags[img.repository] || ''}
                    disabled={trivyMissing || img.tags.length === 0}
                    onChange={(e) =>
                      setTags((t) => ({
                        ...t,
                        [img.repository]: e.target.value,
                      }))
                    }
                  >
                    {img.tags.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <div className="sec-card-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={trivyMissing || submitting || refs.length === 0}
          onClick={() => void submit()}
        >
          {submitting
            ? 'Adding…'
            : `Add selected${refs.length ? ` (${refs.length})` : ''}`}
        </button>
      </div>
    </div>
  )
}

const ClusterImport = ({
  status,
  onQueued,
}: {
  status: SbomScannerStatus | null
  onQueued: (msg: string) => void
}) => {
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const missing = status ? !status.trivy_operator_installed : false

  const submit = async () => {
    setSubmitting(true)
    setError(null)
    try {
      const queued = await importClusterSboms()
      onQueued(
        queued.length
          ? `Added ${plural(queued.length, 'cluster image')}. Checking now.`
          : 'No cluster images found yet.',
      )
    } catch (err) {
      const statusCode = axios.isAxiosError(err)
        ? err.response?.status
        : undefined
      setError(
        getErrorMessage(
          err,
          statusCode === 409
            ? 'trivy-operator is not installed in the cluster.'
            : 'Could not import from the cluster.',
        ),
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="sec-card">
      <h4>From the cluster</h4>
      <p className="sec-muted sec-small">Every image running in the cluster.</p>
      {missing && (
        <div className="sec-banner sec-banner--info" role="status">
          trivy-operator is not installed in the cluster, so this option is off.
        </div>
      )}
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}
      <div className="sec-card-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={missing || submitting}
          onClick={() => void submit()}
        >
          {submitting ? 'Importing…' : 'Import from cluster'}
        </button>
      </div>
    </div>
  )
}

type OnQueued = (msg: string, view?: View) => void

interface UploadFormProps {
  title: string
  hint: string
  fileLabel: string
  missingFileMsg: string
  failMsg: string
  upload: (file: File, product: string, version?: string) => Promise<unknown>
  onDone: (product: string) => void
}

const UploadForm = ({
  title,
  hint,
  fileLabel,
  missingFileMsg,
  failMsg,
  upload,
  onDone,
}: UploadFormProps) => {
  const [file, setFile] = useState<File | null>(null)
  const [product, setProduct] = useState('')
  const [version, setVersion] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const ids = useId()

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!file) return setError(missingFileMsg)
    if (!product.trim()) return setError('Enter a product name.')
    if (file.size > MAX_UPLOAD_BYTES)
      return setError('The file is larger than 20 MB.')
    setSubmitting(true)
    setError(null)
    try {
      const name = product.trim()
      await upload(file, name, version.trim() || undefined)
      setFile(null)
      setProduct('')
      setVersion('')
      if (fileInput.current) fileInput.current.value = ''
      onDone(name)
    } catch (err) {
      setError(getErrorMessage(err, failMsg))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form className="sec-card" onSubmit={submit} noValidate>
      <h4>{title}</h4>
      <p className="sec-muted sec-small">{hint}</p>
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}
      <label className="mgmt-users-label" htmlFor={`${ids}-file`}>
        {fileLabel}
      </label>
      <input
        id={`${ids}-file`}
        ref={fileInput}
        type="file"
        className="sec-file"
        accept=".json,application/json"
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
      />
      <label className="mgmt-users-label" htmlFor={`${ids}-product`}>
        Product
      </label>
      <input
        id={`${ids}-product`}
        className="mgmt-users-input"
        value={product}
        onChange={(e) => setProduct(e.target.value)}
        placeholder="e.g. billing-service"
      />
      <label className="mgmt-users-label" htmlFor={`${ids}-version`}>
        Version (optional)
      </label>
      <input
        id={`${ids}-version`}
        className="mgmt-users-input"
        value={version}
        onChange={(e) => setVersion(e.target.value)}
        placeholder="e.g. 1.4.2"
      />
      <div className="sec-card-actions">
        <button type="submit" className="btn btn-primary" disabled={submitting}>
          {submitting ? 'Uploading…' : 'Upload'}
        </button>
      </div>
    </form>
  )
}

const ClusterConfigScan = ({ onQueued }: { onQueued: OnQueued }) => {
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async () => {
    setSubmitting(true)
    setError(null)
    try {
      const queued = await scanClusterConfig()
      onQueued(
        queued.length
          ? `Checked cluster configuration in ${plural(queued.length, 'namespace')}.`
          : 'Checked cluster configuration.',
        'secrets',
      )
    } catch (err) {
      const statusCode = axios.isAxiosError(err)
        ? err.response?.status
        : undefined
      setError(
        getErrorMessage(
          err,
          statusCode === 409
            ? 'No cluster is connected.'
            : 'Could not scan the cluster configuration.',
        ),
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="sec-card">
      <h4>Cluster configuration</h4>
      <p className="sec-muted sec-small">
        Looks for credentials written directly into pod environment variables
        and ConfigMaps.
      </p>
      {error && (
        <div className="mgmt-status error" role="alert">
          {error}
        </div>
      )}
      <div className="sec-card-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={submitting}
          onClick={() => void submit()}
        >
          {submitting ? 'Scanning…' : 'Scan cluster configuration'}
        </button>
      </div>
    </div>
  )
}

const AddProductModal = ({
  status,
  onQueued,
  onClose,
}: {
  status: SbomScannerStatus | null
  onQueued: OnQueued
  onClose: () => void
}) => (
  <Modal title="Add product" onClose={onClose} wide>
    <h4 className="sec-add-heading">Packages and vulnerabilities</h4>
    <div className="sec-add">
      <RegistryScan status={status} onQueued={onQueued} />
      <ClusterImport status={status} onQueued={onQueued} />
      <UploadForm
        title="Upload a file"
        hint="CycloneDX or SPDX JSON, up to 20 MB."
        fileLabel="SBOM file"
        missingFileMsg="Choose an SBOM file to upload."
        failMsg="Could not upload the SBOM."
        upload={uploadSbom}
        onDone={(name) => onQueued(`Added ${name}. Checking now.`)}
      />
    </div>
    <h4 className="sec-add-heading">Leaked credentials</h4>
    <div className="sec-add">
      <UploadForm
        title="Upload secret report"
        hint="Trivy or Gitleaks JSON, up to 20 MB."
        fileLabel="Secret report"
        missingFileMsg="Choose a secret report to upload."
        failMsg="Could not upload the secret report."
        upload={uploadSecretReport}
        onDone={(name) =>
          onQueued(`Added the secret report for ${name}.`, 'secrets')
        }
      />
      <ClusterConfigScan onQueued={onQueued} />
    </div>
  </Modal>
)

// ---------------------------------------------------------------------------
// Tab
// ---------------------------------------------------------------------------

type View = 'fixes' | 'secrets' | 'kubernetes' | 'products'

const VIEWS: { id: View; label: string }[] = [
  { id: 'fixes', label: 'What to fix' },
  { id: 'secrets', label: 'Leaked credentials' },
  { id: 'kubernetes', label: 'Kubernetes' },
  { id: 'products', label: 'Products' },
]

/**
 * Management → Security: known vulnerabilities in our products and what to
 * upgrade. Admin-only (ManagementPage never renders it for viewers; the
 * backend router enforces require_admin).
 */
const ManagementSecurity = () => {
  const [view, setView] = useState<View>('fixes')
  const [status, setStatus] = useState<SbomScannerStatus | null>(null)
  const [summary, setSummary] = useState<SbomSummary | null>(null)
  const [documents, setDocuments] = useState<SbomDocumentSummary[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [scan, setScan] = useState<SbomScanState | null>(null)
  const [startingScan, setStartingScan] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [addOpen, setAddOpen] = useState(false)

  const [fixes, setFixes] = useState<SbomFixRow[] | null>(null)
  const [fixesLoading, setFixesLoading] = useState(true)
  const [fixesError, setFixesError] = useState<string | null>(null)
  const [totalToUpgrade, setTotalToUpgrade] = useState<number | null>(null)
  const [productId, setProductId] = useState('')
  const [severity, setSeverity] = useState<'' | SeverityKey>('')
  const [search, setSearch] = useState('')

  const [secrets, setSecrets] = useState<SecretRow[] | null>(null)
  const [secretsLoading, setSecretsLoading] = useState(false)
  const [secretsError, setSecretsError] = useState<string | null>(null)
  const [secretProductId, setSecretProductId] = useState('')
  const [secretSearch, setSecretSearch] = useState('')
  const [showIgnored, setShowIgnored] = useState(false)

  const mounted = useRef(true)
  const fixSeq = useRef(0)
  const secretSeq = useRef(0)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const refresh = useCallback(async () => {
    try {
      const [s, docs] = await Promise.all([
        getSbomSummary(),
        listSbomDocuments(),
      ])
      if (!mounted.current) return
      setSummary(s)
      setDocuments(docs)
      setLoadError(null)
    } catch (err) {
      if (mounted.current)
        setLoadError(getErrorMessage(err, 'Could not load security data.'))
    }
  }, [])

  const loadStatus = useCallback(async () => {
    try {
      const s = await getSbomStatus()
      if (mounted.current) setStatus(s)
    } catch {
      /* the Add modal just doesn't show availability notes */
    }
  }, [])

  const loadScan = useCallback(async () => {
    try {
      const s = await getSbomScanState()
      if (mounted.current) setScan(s)
    } catch {
      /* scan bar keeps its last known state */
    }
  }, [])

  useEffect(() => {
    void loadStatus()
    void refresh()
    void loadScan()
  }, [loadStatus, refresh, loadScan])

  // Fix list: reload when the product filter changes or anything finishes.
  useEffect(() => {
    const mine = ++fixSeq.current
    const pid = productId ? Number(productId) : undefined
    setFixesLoading(true)
    listSbomFixes(pid)
      .then((list) => {
        if (mine !== fixSeq.current || !mounted.current) return
        setFixes(list)
        setFixesError(null)
        if (pid == null) setTotalToUpgrade(list.length)
      })
      .catch((err) => {
        if (mine === fixSeq.current && mounted.current)
          setFixesError(getErrorMessage(err, 'Could not load the fix list.'))
      })
      .finally(() => {
        if (mine === fixSeq.current && mounted.current) setFixesLoading(false)
      })
  }, [productId, refreshKey])

  // Leaked credentials: loaded only while that tab is open.
  const secretsOpen = view === 'secrets'
  useEffect(() => {
    if (!secretsOpen) return
    const mine = ++secretSeq.current
    setSecretsLoading(true)
    listSbomSecrets({
      productId: secretProductId ? Number(secretProductId) : undefined,
      includeIgnored: showIgnored,
    })
      .then((list) => {
        if (mine !== secretSeq.current || !mounted.current) return
        setSecrets(list)
        setSecretsError(null)
      })
      .catch((err) => {
        if (mine === secretSeq.current && mounted.current)
          setSecretsError(
            getErrorMessage(err, 'Could not load leaked credentials.'),
          )
      })
      .finally(() => {
        if (mine === secretSeq.current && mounted.current)
          setSecretsLoading(false)
      })
  }, [secretsOpen, secretProductId, showIgnored, refreshKey])

  // Drop a product filter whose product was deleted.
  useEffect(() => {
    if (!documents) return
    const exists = (id: string) => documents.some((d) => String(d.id) === id)
    if (productId && !exists(productId)) setProductId('')
    if (secretProductId && !exists(secretProductId)) setSecretProductId('')
  }, [documents, productId, secretProductId])

  const scanRunning = scan?.status === 'running'
  const scanWasRunning = useRef(false)

  // Fast poll while a scan runs; slow poll otherwise so a scheduled scan shows up.
  useEffect(() => {
    const t = window.setInterval(
      () => {
        void loadScan()
        if (scanRunning) void refresh()
      },
      scanRunning ? POLL_INTERVAL_MS : SCAN_IDLE_POLL_MS,
    )
    return () => window.clearInterval(t)
  }, [scanRunning, loadScan, refresh])

  // A scan just finished: reload everything once with its results.
  useEffect(() => {
    if (scanRunning) {
      scanWasRunning.current = true
    } else if (scanWasRunning.current) {
      scanWasRunning.current = false
      void refresh()
      setRefreshKey((k) => k + 1)
    }
  }, [scanRunning, refresh])

  const anyBusy = (documents ?? []).some(isBusy)
  const wasBusy = useRef(false)

  // Poll while background work is running; stop when idle or on unmount.
  useEffect(() => {
    if (!anyBusy) {
      if (wasBusy.current) {
        // Work just finished: reload the fix list once.
        wasBusy.current = false
        setRefreshKey((k) => k + 1)
      }
      return
    }
    wasBusy.current = true
    const t = window.setInterval(() => void refresh(), POLL_INTERVAL_MS)
    return () => window.clearInterval(t)
  }, [anyBusy, refresh])

  const afterChange = () => {
    void refresh()
    setRefreshKey((k) => k + 1)
  }

  const onQueued: OnQueued = (msg, target = 'products') => {
    setNotice(msg)
    setActionError(null)
    setAddOpen(false)
    setView(target)
    afterChange()
  }

  const handleIgnore = async (fingerprint: string, reason: string) => {
    await ignoreSbomSecret(fingerprint, reason)
    afterChange()
  }

  const handleUnignore = async (fingerprint: string) => {
    await unignoreSbomSecret(fingerprint)
    afterChange()
  }

  const closeAdd = useCallback(() => setAddOpen(false), [])

  const handleRunNow = async () => {
    setStartingScan(true)
    setActionError(null)
    try {
      setScan(await runSbomScanNow())
      setNotice('Scan started.')
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setNotice('A scan is already running.')
        void loadScan()
      } else {
        setActionError(getErrorMessage(err, 'Could not start the scan.'))
      }
    } finally {
      setStartingScan(false)
    }
  }

  const viewFixesFor = (id: number) => {
    setProductId(String(id))
    setSeverity('')
    setSearch('')
    setView('fixes')
  }

  const viewSecretsFor = (id: number) => {
    setSecretProductId(String(id))
    setSecretSearch('')
    setView('secrets')
  }

  const docs = documents ?? []

  return (
    <section className="mgmt-section sec-root" aria-label="Security">
      <div className="mgmt-section-headline">
        <h3>Security</h3>
        <p>
          Known vulnerabilities and leaked credentials in our products, and what
          to do about them.
        </p>
      </div>

      <ScanBar
        scan={scan}
        starting={startingScan}
        onRunNow={() => void handleRunNow()}
      />

      <SummaryStrip summary={summary} toUpgrade={totalToUpgrade} />

      <div className="sec-tabs" role="group" aria-label="Security view">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            type="button"
            className={`sec-tab${view === v.id ? ' active' : ''}`}
            aria-pressed={view === v.id}
            onClick={() => setView(v.id)}
          >
            {v.label}
          </button>
        ))}
        {anyBusy && (
          <span className="sec-working" role="status">
            <span className="sec-spinner" aria-hidden="true" /> Working…
          </span>
        )}
      </div>

      {loadError && (
        <div className="mgmt-status error" role="alert">
          {loadError}
        </div>
      )}
      {actionError && (
        <div className="mgmt-status error" role="alert">
          {actionError}
        </div>
      )}
      {notice && (
        <div className="mgmt-status success sec-notice" role="status">
          <span>{notice}</span>
          <button
            type="button"
            className="sec-dismiss"
            aria-label="Dismiss"
            onClick={() => setNotice(null)}
          >
            ×
          </button>
        </div>
      )}

      {documents === null && !loadError ? (
        <div className="mgmt-loading">Loading…</div>
      ) : (
        <>
          {view === 'fixes' && (
            <FixList
              documents={docs}
              fixes={fixes}
              loading={fixesLoading}
              error={fixesError}
              anyBusy={anyBusy}
              productId={productId}
              onProductChange={setProductId}
              severity={severity}
              onSeverityChange={setSeverity}
              search={search}
              onSearchChange={setSearch}
              onAdd={() => setAddOpen(true)}
            />
          )}
          {view === 'secrets' && (
            <SecretList
              documents={docs}
              rows={secrets}
              loading={secretsLoading}
              error={secretsError}
              productId={secretProductId}
              onProductChange={setSecretProductId}
              search={secretSearch}
              onSearchChange={setSecretSearch}
              showIgnored={showIgnored}
              onShowIgnoredChange={setShowIgnored}
              onIgnore={handleIgnore}
              onUnignore={handleUnignore}
            />
          )}
          {view === 'kubernetes' && <SecurityPosture />}
          {view === 'products' && (
            <Products
              documents={docs}
              onChanged={afterChange}
              onError={setActionError}
              onViewFixes={viewFixesFor}
              onViewSecrets={viewSecretsFor}
              onAdd={() => setAddOpen(true)}
            />
          )}
        </>
      )}

      {addOpen && (
        <AddProductModal
          status={status}
          onQueued={onQueued}
          onClose={closeAdd}
        />
      )}
    </section>
  )
}

export default ManagementSecurity
