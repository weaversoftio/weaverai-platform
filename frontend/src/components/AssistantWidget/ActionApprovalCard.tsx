import { useEffect, useState } from 'react'
import type { AssistantAction } from '@/types/domain'
import { approveAction, rejectAction } from '@/services/api'
import './ActionApprovalCard.css'

interface ActionApprovalCardProps {
  action: AssistantAction
}

const RESULT_COLLAPSE_THRESHOLD = 240

function prettyJson(raw: string | null): string {
  if (!raw) return ''
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}

/** Renders a pending/decided tool-call action inline in the transcript, in
 * place of its associated raw `role="tool"` message. */
const ActionApprovalCard = ({ action }: ActionApprovalCardProps) => {
  const [submitting, setSubmitting] = useState<'approve' | 'reject' | null>(
    null,
  )
  const [resultExpanded, setResultExpanded] = useState(false)

  // The real transition arrives via SSE — once it does, clear the optimistic
  // "submitting" lock so a re-render (e.g. a later action) isn't stuck.
  useEffect(() => {
    if (action.status !== 'pending') setSubmitting(null)
  }, [action.status])

  const args = prettyJson(action.arguments_json)
  const result = prettyJson(action.result_json)
  const resultIsLong = result.length > RESULT_COLLAPSE_THRESHOLD

  const handleApprove = async () => {
    if (submitting) return
    setSubmitting('approve')
    try {
      await approveAction(action.id)
    } catch (error) {
      console.error('Failed to approve action:', error)
      setSubmitting(null)
    }
  }

  const handleReject = async () => {
    if (submitting) return
    setSubmitting('reject')
    try {
      await rejectAction(action.id)
    } catch (error) {
      console.error('Failed to reject action:', error)
      setSubmitting(null)
    }
  }

  return (
    <div
      className={`assistant-action-card assistant-action-${action.status}`}
      data-testid="assistant-action-card"
    >
      <div className="assistant-action-header">
        <span className="assistant-action-tool-name">{action.tool_name}</span>
        <span className="assistant-action-status-badge">{action.status}</span>
      </div>
      {args && (
        <pre className="assistant-action-args">
          <code>{args}</code>
        </pre>
      )}

      {action.status === 'pending' && (
        <div className="assistant-action-buttons">
          <button
            type="button"
            className="assistant-action-btn assistant-action-btn-approve"
            onClick={handleApprove}
            disabled={submitting !== null}
          >
            {submitting === 'approve' ? 'Approving…' : 'Approve'}
          </button>
          <button
            type="button"
            className="assistant-action-btn assistant-action-btn-reject"
            onClick={handleReject}
            disabled={submitting !== null}
          >
            {submitting === 'reject' ? 'Rejecting…' : 'Reject'}
          </button>
        </div>
      )}

      {(action.status === 'approved' || action.status === 'executed') && (
        <div className="assistant-action-result">
          <div className="assistant-action-result-label">Executed</div>
          {result && (
            <>
              <pre
                className={`assistant-action-result-body${
                  resultIsLong && !resultExpanded ? ' collapsed' : ''
                }`}
              >
                <code>{result}</code>
              </pre>
              {resultIsLong && (
                <button
                  type="button"
                  className="assistant-action-toggle-result"
                  onClick={() => setResultExpanded((prev) => !prev)}
                >
                  {resultExpanded ? 'Show less' : 'Show more'}
                </button>
              )}
            </>
          )}
        </div>
      )}

      {action.status === 'rejected' && (
        <div className="assistant-action-result assistant-action-rejected-label">
          Rejected
        </div>
      )}

      {action.status === 'failed' && (
        <div className="assistant-action-result assistant-action-failed-label">
          <div className="assistant-action-result-label">Failed</div>
          {result && (
            <pre className="assistant-action-result-body">
              <code>{result}</code>
            </pre>
          )}
        </div>
      )}
    </div>
  )
}

export default ActionApprovalCard
