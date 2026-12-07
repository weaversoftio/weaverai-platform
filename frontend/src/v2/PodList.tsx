import { useState } from 'react'
import type { Pod } from '@/types/domain'
import { podLevel, sortPods } from './podHealth'
import { IconAssistant, IconHelpCircle, IconTerminal } from './icons'
import { podReasonHint } from './podHints'

const COLLAPSED_COUNT = 6

/** Pod table for the v2 app page: name, status, readiness, restarts, age. */
export default function PodList({
  pods,
  onLogs,
  onWhy,
  onAsk,
  askingPod,
}: {
  pods: Pod[]
  onLogs?: (pod: Pod) => void
  /** Explain why a not-ready pod is stuck (shows a "Why?" button on those rows). */
  onWhy?: (pod: Pod) => void
  /** Ask the Platform Assistant about a not-ready pod. */
  onAsk?: (pod: Pod) => void
  /** Name of the pod an Ask is in flight for (its button is disabled). */
  askingPod?: string | null
}) {
  const [showAll, setShowAll] = useState(false)
  const sorted = sortPods(pods)
  const live = sorted.filter((p) => podLevel(p) !== 'done')
  const readyCount = live.filter((p) => podLevel(p) === 'green').length
  const visible = showAll ? sorted : sorted.slice(0, COLLAPSED_COUNT)
  const hasActions = Boolean(onLogs || onWhy || onAsk)

  return (
    <section className="v2-pods" aria-label="Pods">
      <div className="v2-pods-head">
        <h2>Pods</h2>
        <span className="v2-pods-summary">
          {readyCount}/{live.length} ready
        </span>
      </div>
      <ul className="v2-pods-list">
        <li
          className={`v2-pod v2-pod-header${hasActions ? ' v2-pod-with-logs' : ''}`}
          aria-hidden="true"
        >
          <span />
          <span>Name</span>
          <span>Status</span>
          <span>Ready</span>
          <span>Restarts</span>
          <span>Age</span>
          {hasActions && <span />}
        </li>
        {visible.map((pod) => {
          const level = podLevel(pod)
          const stuck = level === 'red' || level === 'yellow'
          return (
            <li
              className={`v2-pod v2-pod-${level}${hasActions ? ' v2-pod-with-logs' : ''}`}
              key={pod.name}
            >
              <span className="v2-pod-dot" aria-hidden="true" />
              <span className="v2-pod-name" title={pod.name}>
                {pod.name}
              </span>
              <span className="v2-pod-cell v2-pod-status" data-label="Status">
                <span>{pod.status ?? '—'}</span>
                {pod.reason &&
                  pod.reason !== pod.status &&
                  (level === 'red' || level === 'yellow') && (
                    <span
                      className="v2-pod-reason"
                      title={podReasonHint(pod.reason) ?? undefined}
                    >
                      {pod.reason}
                    </span>
                  )}
              </span>
              <span className="v2-pod-cell" data-label="Ready">
                {String(pod.ready ?? '—')}
              </span>
              <span
                className={`v2-pod-cell${(pod.restarts ?? 0) > 0 ? ' v2-pod-warn' : ''}`}
                data-label="Restarts"
              >
                {pod.restarts ?? 0}
              </span>
              <span className="v2-pod-cell" data-label="Age">
                {pod.age ?? '—'}
              </span>
              {hasActions && (
                <span className="v2-pod-actions">
                  <span className="v2-pod-action-slot">
                    {onWhy && stuck && (
                      <button
                        type="button"
                        className="v2-btn v2-btn-sm v2-btn-icon v2-pod-why-btn"
                        onClick={() => onWhy(pod)}
                        aria-label={`Why is ${pod.name} not ready`}
                        title="Why is it stuck?"
                      >
                        <IconHelpCircle size={14} />
                      </button>
                    )}
                  </span>
                  <span className="v2-pod-action-slot">
                    {onAsk && stuck && (
                      <button
                        type="button"
                        className="v2-btn v2-btn-sm v2-btn-icon v2-pod-ask-btn"
                        onClick={() => onAsk(pod)}
                        disabled={askingPod === pod.name}
                        aria-label={`Ask the assistant about ${pod.name}`}
                        title={
                          askingPod === pod.name
                            ? 'Asking the assistant…'
                            : 'Ask the assistant'
                        }
                      >
                        <IconAssistant size={14} />
                      </button>
                    )}
                  </span>
                  <span className="v2-pod-action-slot">
                    {onLogs && (
                      <button
                        type="button"
                        className="v2-btn v2-btn-sm v2-btn-icon v2-pod-logs-btn"
                        onClick={() => onLogs(pod)}
                        aria-label={`View logs for ${pod.name}`}
                        title="Logs"
                      >
                        <IconTerminal size={14} />
                      </button>
                    )}
                  </span>
                </span>
              )}
            </li>
          )
        })}
      </ul>
      {sorted.length > COLLAPSED_COUNT && (
        <button
          type="button"
          className="v2-pods-toggle"
          onClick={() => setShowAll((v) => !v)}
        >
          {showAll ? 'Show fewer' : `Show all ${sorted.length}`}
        </button>
      )}
    </section>
  )
}
