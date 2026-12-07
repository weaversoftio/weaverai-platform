import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  listFeedback,
  setFeedbackStatus,
  type FeedbackItem,
  type FeedbackType,
  type FeedbackStatus,
} from '../../services/api'
import { getErrorMessage } from '../../utils/errors'
import InboxPager from './InboxPager'
import {
  formatDate,
  formatTime,
  inDateRange,
  pageCount,
  pageSlice,
  parseUtc,
} from './inboxUtils'

const STATUSES: FeedbackStatus[] = ['new', 'replied', 'closed']
const TYPES: FeedbackType[] = ['bug', 'idea', 'question']

/** In-app feedback: the latest items with a status the team sets by hand. */
const ManagementFeedback = () => {
  const [items, setItems] = useState<FeedbackItem[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState<Set<number>>(new Set())
  const [typeFilter, setTypeFilter] = useState<FeedbackType | ''>('')
  const [statusFilter, setStatusFilter] = useState<FeedbackStatus | ''>('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)

  const filtered = useMemo(
    () =>
      (items ?? []).filter(
        (i) =>
          (!typeFilter || i.type === typeFilter) &&
          (!statusFilter || i.status === statusFilter) &&
          inDateRange(i.created_at, from, to),
      ),
    [items, typeFilter, statusFilter, from, to],
  )
  const current = Math.min(page, pageCount(filtered.length))
  const hasFilter = Boolean(typeFilter || statusFilter || from || to)
  const filter =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v)
      setPage(1)
    }

  const load = useCallback(async () => {
    try {
      setItems(await listFeedback())
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load feedback.'))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const changeStatus = async (id: number, status: FeedbackStatus) => {
    setError(null)
    setPending((p) => new Set(p).add(id))
    try {
      const updated = await setFeedbackStatus(id, status)
      setItems((rows) => rows?.map((r) => (r.id === id ? updated : r)) ?? rows)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to update the status.'))
    } finally {
      setPending((p) => {
        const next = new Set(p)
        next.delete(id)
        return next
      })
    }
  }

  return (
    <section
      className="mgmt-section mgmt-section--card"
      aria-label="Feedback"
      style={{ marginTop: 24 }}
    >
      <div className="mgmt-section-headline">
        <h3>Feedback</h3>
        <p>
          Messages signed-in users send from the account menu. Set the status as
          you handle them.
        </p>
      </div>
      {error && (
        <div
          className="apps-bundle-form__error"
          role="alert"
          style={{ marginBottom: 12 }}
        >
          {error}
        </div>
      )}
      {items && items.length === 0 && <p>No feedback yet.</p>}
      {items && items.length > 0 && (
        <>
          <div
            className="inbox-filters"
            role="group"
            aria-label="Filter feedback"
          >
            <label className="inbox-filter">
              <span>From</span>
              <input
                type="date"
                value={from}
                max={to || undefined}
                onChange={(e) => filter(setFrom)(e.target.value)}
              />
            </label>
            <label className="inbox-filter">
              <span>To</span>
              <input
                type="date"
                value={to}
                min={from || undefined}
                onChange={(e) => filter(setTo)(e.target.value)}
              />
            </label>
            <label className="inbox-filter">
              <span>Type</span>
              <select
                value={typeFilter}
                onChange={(e) =>
                  filter(setTypeFilter)(e.target.value as FeedbackType | '')
                }
              >
                <option value="">All</option>
                {TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <label className="inbox-filter">
              <span>Status</span>
              <select
                value={statusFilter}
                onChange={(e) =>
                  filter(setStatusFilter)(e.target.value as FeedbackStatus | '')
                }
              >
                <option value="">All</option>
                {STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </select>
            </label>
            {hasFilter && (
              <button
                type="button"
                className="inbox-pager-btn"
                onClick={() => {
                  setTypeFilter('')
                  setStatusFilter('')
                  setFrom('')
                  setTo('')
                  setPage(1)
                }}
              >
                Clear filters
              </button>
            )}
          </div>
          {filtered.length === 0 ? (
            <p className="apps-bundle-form__hint">
              No feedback matches the filters.
            </p>
          ) : (
            <div className="inbox-table-wrap">
              <table className="inbox-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Type</th>
                    <th>Message</th>
                    <th>User</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {pageSlice(filtered, current).map((i) => {
                    const when = parseUtc(i.created_at)
                    const meta = [
                      i.context?.page,
                      i.context?.version && `v${i.context.version}`,
                      i.context?.browser,
                    ].filter(Boolean)
                    return (
                      <tr key={i.id}>
                        <td className="inbox-nowrap">
                          <div>{formatDate(when)}</div>
                          <div className="inbox-meta">{formatTime(when)}</div>
                        </td>
                        <td>
                          <span className="inbox-badge">{i.type}</span>
                        </td>
                        <td className="inbox-message">
                          <div style={{ whiteSpace: 'pre-wrap' }}>
                            {i.message}
                          </div>
                          {meta.length > 0 && (
                            <div
                              className="inbox-meta"
                              title={String(i.context?.browser ?? '')}
                            >
                              {meta.join(' · ')}
                            </div>
                          )}
                        </td>
                        <td>
                          <div>
                            {i.username} · {i.role}
                          </div>
                          <div className="inbox-meta">{i.reply_email}</div>
                        </td>
                        <td>
                          <select
                            className="inbox-status"
                            data-status={i.status}
                            aria-label={`Status for ${i.id}`}
                            value={i.status}
                            disabled={pending.has(i.id)}
                            onChange={(e) =>
                              void changeStatus(
                                i.id,
                                e.target.value as FeedbackStatus,
                              )
                            }
                          >
                            {STATUSES.map((st) => (
                              <option key={st} value={st}>
                                {st}
                              </option>
                            ))}
                          </select>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          <InboxPager
            total={filtered.length}
            page={current}
            onPage={setPage}
            label="Feedback"
          />
        </>
      )}
    </section>
  )
}

export default ManagementFeedback
