import { useCallback, useEffect, useRef, useState } from 'react'
import { getErrorMessage } from '@/utils/errors'
import type { PodDiagnosis } from '@/types/domain'
import { Skeleton } from './Skeleton'
import { IconRotateCcw, IconX } from './icons'

interface Props {
  podName: string
  fetchDiagnosis: () => Promise<PodDiagnosis>
  onClose: () => void
  /** Offered once loaded: hand this diagnosis to the Platform Assistant. */
  onAsk?: (diagnosis: PodDiagnosis) => void
}

/** "3m ago" for an ISO timestamp; empty when unknown. */
const ago = (iso?: string | null): string => {
  if (!iso) return ''
  const secs = Math.max(
    0,
    Math.round((Date.now() - new Date(iso).getTime()) / 1000),
  )
  if (secs < 60) return `${secs}s ago`
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`
  return `${Math.floor(secs / 86400)}d ago`
}

/**
 * Why a pod is not ready: a plain-language headline and hint, then the details
 * Kubernetes gives (container states, unmet conditions, recent events).
 */
export default function PodDiagnosisModal({
  podName,
  fetchDiagnosis,
  onClose,
  onAsk,
}: Props) {
  const [data, setData] = useState<PodDiagnosis | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const fetchRef = useRef(fetchDiagnosis)
  fetchRef.current = fetchDiagnosis
  const alive = useRef(true)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetchRef.current()
      if (alive.current) setData(res)
    } catch (err) {
      if (alive.current)
        setError(getErrorMessage(err, 'Could not read the pod details.'))
    } finally {
      if (alive.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    alive.current = true
    void load()
    return () => {
      alive.current = false
    }
  }, [load])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const unmet = (data?.conditions ?? []).filter((c) => c.status !== 'True')

  return (
    <div
      className="v2-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="v2-modal v2-diag"
        role="dialog"
        aria-modal="true"
        aria-label={`Why ${podName} is not ready`}
      >
        <header className="v2-diag-head">
          <h2 title={podName}>{podName}</h2>
          <div className="v2-logs-actions">
            {onAsk && data && (
              <button
                type="button"
                className="v2-btn v2-btn-sm v2-btn-primary"
                onClick={() => onAsk(data)}
              >
                Ask Assistant
              </button>
            )}
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={() => void load()}
              disabled={loading}
            >
              <IconRotateCcw size={14} />
              Refresh
            </button>
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={onClose}
              autoFocus
            >
              <IconX size={14} />
              Close
            </button>
          </div>
        </header>

        {error && (
          <div className="error-message" role="alert">
            {error}
          </div>
        )}
        {loading && !data && !error && (
          <div role="status" aria-label="Loading diagnosis" aria-busy="true">
            <Skeleton w="60%" h={22} />
            <Skeleton w="90%" h={14} />
          </div>
        )}

        {data && (
          <div className="v2-diag-body">
            <section className="v2-diag-summary">
              <h3>{data.headline}</h3>
              {data.hint && <p className="v2-diag-hint">{data.hint}</p>}
              {data.detail && <p className="v2-diag-detail">{data.detail}</p>}
            </section>

            {data.containers.length > 0 && (
              <section aria-label="Containers">
                <h4>Containers</h4>
                <ul className="v2-diag-list">
                  {data.containers.map((c) => (
                    <li key={`${c.init ? 'init-' : ''}${c.name}`}>
                      <span className="v2-diag-name">
                        {c.init ? `${c.name} (init)` : c.name}
                      </span>
                      <span>
                        {c.state}
                        {c.reason ? ` · ${c.reason}` : ''}
                        {c.exit_code != null ? ` · exit ${c.exit_code}` : ''}
                      </span>
                      <span className="v2-diag-muted">
                        {c.restart_count > 0
                          ? `${c.restart_count} restarts · `
                          : ''}
                        {c.image ?? ''}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {unmet.length > 0 && (
              <section aria-label="Conditions not met">
                <h4>Conditions not met</h4>
                <ul className="v2-diag-list">
                  {unmet.map((c) => (
                    <li key={c.type}>
                      <span className="v2-diag-name">{c.type}</span>
                      <span>
                        {[c.reason, c.message].filter(Boolean).join(': ')}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section aria-label="Events">
              <h4>Recent events</h4>
              {data.events.length === 0 ? (
                <p className="v2-diag-muted">
                  No recent events. Kubernetes keeps them for about an hour.
                </p>
              ) : (
                <ul className="v2-diag-list">
                  {data.events.map((e, i) => (
                    <li
                      key={`${e.reason}-${i}`}
                      className={
                        e.type === 'Warning' ? 'v2-diag-warning' : undefined
                      }
                    >
                      <span className="v2-diag-name">{e.reason}</span>
                      <span>
                        {e.message}
                        {e.count > 1 ? ` ×${e.count}` : ''}
                      </span>
                      <span className="v2-diag-muted">{ago(e.last_seen)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  )
}
