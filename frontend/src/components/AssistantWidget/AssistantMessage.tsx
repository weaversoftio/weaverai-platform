import ReactMarkdown from 'react-markdown'
import type { AssistantMessage } from '@/types/domain'
import { isAssistantErrorContent } from './assistantErrorContent'
import './AssistantMessage.css'

interface AssistantMessageBubbleProps {
  message: AssistantMessage
}

/** Renders one chat bubble. `role="tool"` messages are never passed in here
 * — the panel filters them out and renders an ActionApprovalCard instead. */
const AssistantMessageBubble = ({ message }: AssistantMessageBubbleProps) => {
  const isUser = message.role === 'user'
  const isErrorContent = !isUser && isAssistantErrorContent(message.content)

  return (
    <div
      className={`assistant-message assistant-message-${isUser ? 'user' : 'assistant'}${
        isErrorContent ? ' assistant-message-error' : ''
      }`}
    >
      {isUser ? (
        <div className="assistant-message-text">{message.content}</div>
      ) : (
        <div className="assistant-message-text assistant-message-markdown">
          {message.content ? (
            <ReactMarkdown>{message.content}</ReactMarkdown>
          ) : (
            <span className="assistant-message-placeholder">…</span>
          )}
        </div>
      )}
    </div>
  )
}

export default AssistantMessageBubble
