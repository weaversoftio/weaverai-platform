import { useEffect, useState } from 'react'
import { getAppHistory, type AppHistoryEvent } from '@/services/api'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import { getErrorMessage } from '@/utils/errors'
import { Skeleton } from './Skeleton'

const POLL_MS = 60000

/** The API sends UTC timestamps without a zone; read them as UTC. */
const parseUtc = (iso: string): Date =>
  new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`)

const ago = (iso: string): string => {
  const secs = Math.max(
    0,
    Math.round((Date.now() - parseUtc(iso).getTime()) / 1000),
  )
  if (secs < 60) return `${secs}s ago`
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`
  return `${Math.floor(secs / 86400)}d ago`
}

const TONE: Record<string, string> = {
  install: 'blue',
  upgrade: 'blue',
  uninstall: 'red',
}

/** Who changed this app and when (admin-only). `refreshKey` forces a refetch. */
export default function AppHistory({
  name,
  refreshKey = 0,
}: {
  name: string
  refreshKey?: number
}) {
  const [events, setEvents] = useState<AppHistoryEvent[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!name) return undefined
    return startAdaptivePoll(
      async () => {
        try {
          const res = await getAppHistory(name, 50)
          setEvents(res.events ?? [])
          setError(null)
        } catch (err) {
          setError(getErrorMessage(err, 'Failed to load history.'))
          throw err
        }
        return false
      },
      { activeMs: POLL_MS, idleMs: POLL_MS },
    )
  }, [name, refreshKey])

  return (
    <section className="v2-pods v2-hist" aria-label="History">
      <div className="v2-pods-head">
        <h2>History</h2>
      </div>
      {events === null && !error ? (
        <div
          className="v2-skeleton-lines"
          role="status"
          aria-busy="true"
          aria-label="Loading history"
        >
          <Skeleton w="100%" h={44} radius={6} />
        </div>
      ) : events === null ? (
        <p className="v2-res-note">{error}</p>
      ) : events.length === 0 ? (
        <p className="v2-res-note">
          No recorded changes yet. Changes made from the platform will appear
          here.
        </p>
      ) : (
        <table className="v2-hist-table">
          <thead>
            <tr>
              <th>When</th>
              <th>Action</th>
              <th>Who</th>
              <th>Image / version</th>
            </tr>
          </thead>
          <tbody>
            {events.map((e) => (
              <tr key={e.id}>
                <td title={parseUtc(e.created_at).toLocaleString()}>
                  {ago(e.created_at)}
                </td>
                <td>
                  <span
                    className={`v2-hist-badge v2-hist-badge-${TONE[e.action] ?? 'neutral'}`}
                  >
                    {e.action}
                  </span>
                </td>
                <td>
                  {e.actor || '—'}
                  {e.via !== 'ui' && (
                    <span className="v2-hist-via"> via {e.via}</span>
                  )}
                </td>
                <td>{e.image_tag || e.chart_version || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
