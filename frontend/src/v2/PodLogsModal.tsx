import { useCallback, useEffect, useRef, useState } from 'react'
import { getErrorMessage } from '@/utils/errors'
import { Skeleton } from './Skeleton'
import { IconCheck, IconCopy, IconPause, IconPlay, IconX } from './icons'

export interface PodLogsResponse {
  logs?: string
  container?: string
  previous?: boolean
}

interface Props {
  podName: string
  /** Fetch the last `tail` lines of the pod's logs. */
  fetchLogs: (tail: number) => Promise<PodLogsResponse>
  onClose: () => void
  /** Poll interval while open and visible. */
  intervalMs?: number
}

const TAILS = [100, 300, 1000]
const MAX_BACKOFF_MS = 30000

/**
 * Near-live pod logs: re-reads the tail on an interval while the window is open
 * and the tab is visible. Uses the existing snapshot endpoint (no streaming).
 */
export default function PodLogsModal({
  podName,
  fetchLogs,
  onClose,
  intervalMs = 3000,
}: Props) {
  const [text, setText] = useState<string | null>(null)
  const [meta, setMeta] = useState<PodLogsResponse>({})
  const [error, setError] = useState<string | null>(null)
  const [paused, setPaused] = useState(false)
  const [follow, setFollow] = useState(true)
  const [tail, setTail] = useState(300)
  const [copied, setCopied] = useState(false)
  const boxRef = useRef<HTMLPreElement>(null)
  const fetchRef = useRef(fetchLogs)
  fetchRef.current = fetchLogs

  // Polling loop: one request in flight at a time, backing off on errors.
  useEffect(() => {
    if (paused) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let failures = 0

    const tick = async () => {
      if (cancelled) return
      if (document.visibilityState === 'hidden') {
        timer = setTimeout(tick, intervalMs)
        return
      }
      try {
        const res = await fetchRef.current(tail)
        if (cancelled) return
        failures = 0
        setError(null)
        setText(res.logs ?? '')
        setMeta({ container: res.container, previous: res.previous })
      } catch (err) {
        if (cancelled) return
        failures += 1
        setError(getErrorMessage(err, 'Could not read logs.'))
      }
      if (cancelled) return
      const delay = Math.min(intervalMs * 2 ** failures, MAX_BACKOFF_MS)
      timer = setTimeout(tick, failures ? delay : intervalMs)
    }
    void tick()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [paused, tail, intervalMs])

  // Keep the view pinned to the newest line while following.
  useEffect(() => {
    const el = boxRef.current
    if (follow && el) el.scrollTop = el.scrollHeight
  }, [text, follow])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const onScroll = useCallback(() => {
    const el = boxRef.current
    if (!el) return
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24
    setFollow(atBottom)
  }, [])

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text ?? '')
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <div
      className="v2-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="v2-modal v2-logs"
        role="dialog"
        aria-modal="true"
        aria-label={`Logs for ${podName}`}
      >
        <header className="v2-logs-head">
          <div className="v2-logs-title">
            <h2 title={podName}>{podName}</h2>
            <span className={`v2-live${paused ? ' v2-live-paused' : ''}`}>
              <span className="v2-live-dot" />
              {paused ? 'Paused' : 'Live'}
            </span>
            {meta.container && (
              <span className="v2-logs-meta">container: {meta.container}</span>
            )}
            {meta.previous && (
              <span className="v2-logs-meta v2-pod-warn">
                previous container (crashed)
              </span>
            )}
          </div>
          <div className="v2-logs-actions">
            <label>
              Lines{' '}
              <select
                value={tail}
                onChange={(e) => setTail(Number(e.target.value))}
              >
                {TAILS.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                checked={follow}
                onChange={(e) => setFollow(e.target.checked)}
              />{' '}
              Follow
            </label>
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={() => setPaused((p) => !p)}
            >
              {paused ? <IconPlay size={14} /> : <IconPause size={14} />}
              {paused ? 'Resume' : 'Pause'}
            </button>
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={copy}
              disabled={!text}
            >
              {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
              {copied ? 'Copied' : 'Copy'}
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
            {text !== null && ' — showing the last successful read.'}
          </div>
        )}
        {text === null && !error ? (
          <div
            className="v2-logs-loading"
            role="status"
            aria-label="Loading logs"
          >
            <Skeleton w="90%" h={12} />
            <Skeleton w="75%" h={12} />
            <Skeleton w="82%" h={12} />
            <Skeleton w="60%" h={12} spinner />
          </div>
        ) : (
          <pre className="v2-logs-body" ref={boxRef} onScroll={onScroll}>
            {text || 'No log output yet.'}
          </pre>
        )}
      </div>
    </div>
  )
}
