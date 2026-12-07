import { useId, useState } from 'react'
import CopyButton from '@/components/CopyButton/CopyButton'
import './DumpStatus.css'

export interface DumpErrorDetailsProps {
  /** The dump/restore `error` (or `logs`) column, verbatim. */
  error?: string | null
  /** Optional prefix, e.g. "Dump failed". */
  label?: string
}

/**
 * Renders a dump failure so it is actually readable.
 *
 * The old treatment truncated the message to 80 characters in a `title=`
 * tooltip, which hid exactly the part that names the release, the selector and
 * the namespace. Here the first line is the summary and the expanded body is
 * the *complete* string, copyable in one click.
 */
export function DumpErrorDetails({
  error,
  label,
}: DumpErrorDetailsProps): JSX.Element | null {
  const [open, setOpen] = useState(false)
  const bodyId = useId()

  const text = (error ?? '').trim()
  if (!text) return null

  const firstLine = text.split('\n')[0]

  return (
    <div className="dump-error">
      <button
        type="button"
        className="dump-error-toggle"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="dump-error-caret" aria-hidden="true">
          {open ? '▾' : '▸'}
        </span>
        {label && <span className="dump-error-label">{label}</span>}
        <span className="dump-error-summary">{firstLine}</span>
        <span className="dump-error-more">
          {open ? 'Hide full error' : 'Show full error'}
        </span>
      </button>
      {open && (
        <div className="dump-error-body" id={bodyId}>
          <pre className="dump-error-pre">{text}</pre>
          <div className="dump-error-actions">
            <CopyButton text={text} label="Copy error" />
          </div>
        </div>
      )}
    </div>
  )
}

export default DumpErrorDetails
