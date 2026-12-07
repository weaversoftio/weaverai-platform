import type { DumpNearMiss } from '@/types/domain'

export interface NearMissHintProps {
  nearMiss: DumpNearMiss
  namespace?: string | null
  /** Opens the edit region with `release_name` prefilled, dirty and focused. */
  onUseRelease: (name: string) => void
  /** Opens the edit region focused on the label selector. */
  onEditSelector: () => void
}

/**
 * What *does* exist in the namespace, rendered right under the failing field so
 * the fix sits next to the problem.
 *
 * Helm releases come first and are the actionable unit — one click prefills the
 * edit region. The raw `app.kubernetes.io/instance` values are deliberately
 * secondary: they're evidence, not a button. The pod count in the title is what
 * makes "this namespace is empty" read differently from "wrong selector"
 * without any extra copy.
 */
export default function NearMissHint({
  nearMiss,
  namespace,
  onUseRelease,
  onEditSelector,
}: NearMissHintProps): JSX.Element {
  const releases = [...(nearMiss.helm_releases || [])].sort(
    (a, b) => b.pod_count - a.pod_count,
  )
  const labels = [...(nearMiss.instance_labels || [])].sort(
    (a, b) => b.pod_count - a.pod_count,
  )
  const total = nearMiss.pod_count_in_namespace ?? 0
  const pods = (n: number) => `${n} ${n === 1 ? 'pod' : 'pods'}`

  return (
    <div className="dtc-nearmiss">
      <div className="dtc-nearmiss-title">
        Near misses in namespace{namespace ? ` "${namespace}"` : ''} —{' '}
        {pods(total)}
      </div>

      {total === 0 && (
        <p className="dtc-nearmiss-empty">
          Nothing is running in this namespace at all, so the namespace is the
          more likely mistake than the selector.
        </p>
      )}

      {releases.length > 0 && (
        <>
          <div className="dtc-nearmiss-sub">Helm releases here</div>
          <ul className="dtc-nearmiss-list">
            {releases.map((r) => (
              <li key={r.name} className="dtc-nearmiss-row">
                <span className="dtc-nearmiss-name">{r.name}</span>
                <span className="dtc-nearmiss-count">{pods(r.pod_count)}</span>
                <button
                  type="button"
                  className="btn btn-secondary dtc-nearmiss-use"
                  onClick={() => onUseRelease(r.name)}
                >
                  Use this release
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {labels.length > 0 && (
        <>
          <div className="dtc-nearmiss-sub">
            Existing app.kubernetes.io/instance values
          </div>
          <div className="dtc-nearmiss-tags">
            {labels.map((l) => (
              <span key={l.name} className="dtc-nearmiss-tag">
                {l.name} ({l.pod_count})
              </span>
            ))}
          </div>
        </>
      )}

      <div className="dtc-nearmiss-actions">
        <button type="button" className="btn-link" onClick={onEditSelector}>
          Edit the selector by hand
        </button>
      </div>
    </div>
  )
}
