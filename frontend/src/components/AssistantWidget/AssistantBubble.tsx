import { useAssistant } from '@/contexts/AssistantContext'
import { useLocaleScope } from '@/i18n'
import AssistantPanel from './AssistantPanel'
import './AssistantBubble.css'

/** Floating launcher for the Platform Assistant. Renders nothing unless the
 * enclosing AssistantProvider has already gated this in (assistantEnabled &&
 * isAdmin) — that check lives in AssistantProvider, which only mounts this
 * component when `enabled` is true, so no extra gating is needed here. */
const AssistantBubble = () => {
  const { isOpen, toggle } = useAssistant()
  // The widget itself stays English and left-to-right, but it moves to the
  // screen's left edge in Hebrew so it does not cover the mirrored sidebar.
  const { dir } = useLocaleScope()
  const side = dir === 'rtl' ? 'left' : 'right'

  return (
    <>
      <button
        type="button"
        className="assistant-bubble"
        data-side={side}
        onClick={toggle}
        aria-label={
          isOpen ? 'Close Platform Assistant' : 'Open Platform Assistant'
        }
        title="Platform Assistant"
      >
        {isOpen ? (
          <svg
            width="22"
            height="22"
            viewBox="0 0 24 24"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <path
              d="M6 6L18 18M18 6L6 18"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        ) : (
          <svg
            width="24"
            height="24"
            viewBox="0 0 24 24"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <path
              d="M4 12C4 7.58172 7.58172 4 12 4C16.4183 4 20 7.58172 20 12C20 16.4183 16.4183 20 12 20H5.5C4.94772 20 4.5 19.5523 4.5 19V17.5"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <circle cx="9" cy="12" r="1" fill="currentColor" />
            <circle cx="12" cy="12" r="1" fill="currentColor" />
            <circle cx="15" cy="12" r="1" fill="currentColor" />
          </svg>
        )}
      </button>
      {isOpen && <AssistantPanel side={side} />}
    </>
  )
}

export default AssistantBubble
