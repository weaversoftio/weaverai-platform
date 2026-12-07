import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
} from 'react'
import { useNavigate } from 'react-router-dom'
import { useAssistant } from '@/contexts/AssistantContext'
import {
  getConversation,
  postMessage,
  stopConversation,
  subscribeToConversation,
} from '@/services/api'
import type {
  AssistantAction,
  AssistantMessage,
  AssistantStreamEvent,
} from '@/types/domain'
import AssistantMessageBubble from './AssistantMessage'
import ActionApprovalCard from './ActionApprovalCard'
import './AssistantPanel.css'

/** Starter prompts shown on an empty conversation — a mix of read-only
 * lookups (auto-executed, safe to try immediately) and a documentation
 * question, so a first-time admin sees the assistant do something useful
 * without needing to approve anything yet. */
const EXAMPLE_PROMPTS = [
  'What clusters are connected right now?',
  'List installed components and flag anything unhealthy',
  'Are there any failing or crash-looping pods I should know about?',
  'What does the ASSISTANT_FLAG control?',
]

/** How many consecutive "no-op" stream events (no message content change, no
 * pending action) we require before treating a turn as finished. There is no
 * explicit "done" event from the backend today — this is an approximate
 * heuristic, acceptable for v1. */
const IDLE_STREAK_THRESHOLD = 2
const RECONNECT_DELAY_MS = 1500

/** How many consecutive genuine SSE transport failures (the EventSource's
 * `onerror` — a dropped connection, not the normal `idle` no-op timeout
 * above) we retry automatically, with an escalating delay, before giving up
 * and asking the user to retry manually instead of silently retrying
 * forever. */
const MAX_RECONNECT_ATTEMPTS = 4
const RECONNECT_BACKOFF_MS = [1500, 3000, 6000, 10000]

type ConnectionState = 'connected' | 'reconnecting' | 'broken'

function upsertById<T extends { id: number }>(
  list: T[],
  item: T,
  isEqual: (a: T, b: T) => boolean,
): { list: T[]; changed: boolean } {
  const index = list.findIndex((existing) => existing.id === item.id)
  if (index === -1) {
    return { list: [...list, item], changed: true }
  }
  if (isEqual(list[index], item)) {
    return { list, changed: false }
  }
  const next = list.slice()
  next[index] = item
  return { list: next, changed: true }
}

const messagesEqual = (a: AssistantMessage, b: AssistantMessage) =>
  a.content === b.content &&
  a.tool_calls_json === b.tool_calls_json &&
  a.tool_call_id === b.tool_call_id

const actionsEqual = (a: AssistantAction, b: AssistantAction) =>
  a.status === b.status && a.result_json === b.result_json

/** Turn heuristic: a pending action, or the newest message being from the
 * user (assistant hasn't replied yet), means a turn is likely in progress. */
function turnLikelyInProgress(
  messages: AssistantMessage[],
  actions: AssistantAction[],
): boolean {
  if (actions.some((a) => a.status === 'pending')) return true
  const last = messages[messages.length - 1]
  return !!last && last.role === 'user'
}

const AssistantPanel = ({ side = 'right' }: { side?: 'left' | 'right' }) => {
  const {
    conversations,
    conversationsLoading,
    activeConversationId,
    selectConversation,
    startNewConversation,
    deleteConversationById,
    pendingQuestion,
    clearPendingQuestion,
  } = useAssistant()

  const [messages, setMessages] = useState<AssistantMessage[]>([])
  const [actions, setActions] = useState<AssistantAction[]>([])
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [switcherOpen, setSwitcherOpen] = useState(false)
  const navigate = useNavigate()
  const [connectionState, setConnectionState] =
    useState<ConnectionState>('connected')

  const eventSourceRef = useRef<EventSource | null>(null)
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const noChangeStreakRef = useRef(0)
  // Consecutive genuine `onerror` failures — separate from noChangeStreakRef
  // (which tracks the normal idle/no-op cycle) so a quiet-but-healthy
  // conversation is never mistaken for a broken connection.
  const errorStreakRef = useRef(0)
  const transcriptRef = useRef<HTMLDivElement>(null)
  // Set right after `sendContent` creates a brand-new conversation, so the
  // load-conversation effect below (triggered by the same activeConversationId
  // change) skips its own fetch instead of racing the optimistic message we
  // add right after — a freshly created conversation is known-empty, no
  // fetch needed, and fetching anyway risks the response landing after
  // (and overwriting) our optimistic update.
  const skipNextLoadRef = useRef<number | null>(null)

  const closeStream = useCallback(() => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current)
      reconnectTimerRef.current = null
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
      eventSourceRef.current = null
    }
  }, [])

  const handleStreamEvent = useCallback(
    (conversationId: number, event: AssistantStreamEvent) => {
      let changed = false

      if (event.type === 'message') {
        setMessages((prev) => {
          const result = upsertById(prev, event.message, messagesEqual)
          changed = result.changed
          return result.list
        })
      } else if (event.type === 'action') {
        setActions((prev) => {
          const result = upsertById(prev, event.action, actionsEqual)
          changed = changed || result.changed
          return result.list
        })
      } else if (event.type === 'idle') {
        // Backend gave up polling; the connection is about to close on its
        // own. Reconnect shortly if this conversation is still active.
        setBusy(false)
        closeStream()
        reconnectTimerRef.current = setTimeout(() => {
          openStreamRef.current?.(conversationId)
        }, RECONNECT_DELAY_MS)
        return
      }

      setActions((currentActions) => {
        const hasPending = currentActions.some((a) => a.status === 'pending')
        if (changed || hasPending) {
          noChangeStreakRef.current = 0
          setBusy(true)
        } else {
          noChangeStreakRef.current += 1
          if (noChangeStreakRef.current >= IDLE_STREAK_THRESHOLD) {
            setBusy(false)
          }
        }
        return currentActions
      })
    },
    [closeStream],
  )

  // Ref indirection so openStream can be (re)invoked from the reconnect
  // timer/onerror handler without stale-closure issues.
  const openStreamRef = useRef<(conversationId: number) => void>(() => {})

  const openStream = useCallback(
    (conversationId: number) => {
      closeStream()
      const source = subscribeToConversation(
        conversationId,
        (event) => handleStreamEvent(conversationId, event),
        () => {
          // Genuine SSE transport failure — distinct from the `idle` no-op
          // case above, which isn't an error at all. Retry automatically
          // with an escalating delay, up to MAX_RECONNECT_ATTEMPTS; beyond
          // that, stop and let the user retry manually rather than retrying
          // forever with nothing ever shown for it.
          closeStream()
          errorStreakRef.current += 1
          if (errorStreakRef.current > MAX_RECONNECT_ATTEMPTS) {
            setConnectionState('broken')
            return
          }
          setConnectionState('reconnecting')
          const delay =
            RECONNECT_BACKOFF_MS[
              Math.min(
                errorStreakRef.current - 1,
                RECONNECT_BACKOFF_MS.length - 1,
              )
            ]
          reconnectTimerRef.current = setTimeout(() => {
            openStreamRef.current?.(conversationId)
          }, delay)
        },
      )
      source.onopen = () => {
        // Transport recovered — clear the failure streak and any
        // reconnecting/broken indicator, even mid-conversation.
        errorStreakRef.current = 0
        setConnectionState('connected')
      }
      eventSourceRef.current = source
    },
    [closeStream, handleStreamEvent],
  )
  openStreamRef.current = openStream

  const handleManualRetry = useCallback(() => {
    if (activeConversationId == null) return
    errorStreakRef.current = 0
    setConnectionState('connected')
    openStream(activeConversationId)
  }, [activeConversationId, openStream])

  // Load the active conversation's transcript, and open a stream if the
  // most recent turn doesn't look finished yet.
  useEffect(() => {
    closeStream()
    setBusy(false)
    noChangeStreakRef.current = 0
    errorStreakRef.current = 0
    setConnectionState('connected')
    setDetailError(null)

    if (activeConversationId == null) {
      setMessages([])
      setActions([])
      return
    }

    if (skipNextLoadRef.current === activeConversationId) {
      // Just created by sendContent(), which already knows the transcript
      // is empty and is about to post into it itself.
      skipNextLoadRef.current = null
      return
    }

    setMessages([])
    setActions([])
    let cancelled = false
    setDetailLoading(true)
    getConversation(activeConversationId)
      .then((detail) => {
        if (cancelled) return
        setMessages(detail.messages)
        setActions(detail.actions)
        if (turnLikelyInProgress(detail.messages, detail.actions)) {
          setBusy(true)
          openStream(activeConversationId)
        }
      })
      .catch((error) => {
        if (!cancelled) {
          console.error('Failed to load assistant conversation:', error)
          setDetailError('Failed to load this conversation.')
        }
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false)
      })

    return () => {
      cancelled = true
      closeStream()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeConversationId])

  useEffect(() => closeStream, [closeStream])

  // The real transition arrives via SSE (busy flips false once the turn
  // actually stops) — clear the optimistic "stopping" lock once it does,
  // mirroring ActionApprovalCard's submitting-cleared-by-effect pattern.
  useEffect(() => {
    if (!busy) setStopping(false)
  }, [busy])

  useEffect(() => {
    const el = transcriptRef.current
    if (!el) return
    // jsdom (test env) doesn't implement scrollTo — guard defensively.
    if (typeof el.scrollTo === 'function') {
      el.scrollTo({ top: el.scrollHeight })
    } else {
      el.scrollTop = el.scrollHeight
    }
  }, [messages, actions])

  /** Sends `content` into the active conversation, creating one first if
   * none exists yet — so an example prompt works in a single click instead
   * of requiring the conversation to exist already. */
  const sendContent = async (content: string) => {
    const trimmed = content.trim()
    if (!trimmed || sending) return

    setSending(true)
    try {
      let conversationId = activeConversationId
      if (conversationId == null) {
        const created = await startNewConversation()
        if (!created) return
        conversationId = created.id
        skipNextLoadRef.current = created.id
      }

      setDraft('')
      const message = await postMessage(conversationId, trimmed)
      setMessages((prev) => upsertById(prev, message, messagesEqual).list)
      setBusy(true)
      noChangeStreakRef.current = 0
      errorStreakRef.current = 0
      setConnectionState('connected')
      openStream(conversationId)
    } catch (error) {
      console.error('Failed to send message:', error)
      setDraft(trimmed)
    } finally {
      setSending(false)
    }
  }

  const handleSend = () => sendContent(draft)

  // A question handed over by the app ("Ask Assistant"): send it once, into the
  // fresh conversation the context prepared (no active conversation).
  useEffect(() => {
    if (!pendingQuestion) return
    const question = pendingQuestion
    clearPendingQuestion()
    void sendContent(question)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingQuestion])

  const handleStop = async () => {
    if (activeConversationId == null || stopping) return
    setStopping(true)
    try {
      await stopConversation(activeConversationId)
    } catch (error) {
      console.error('Failed to stop the assistant:', error)
      setStopping(false)
    }
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      handleSend()
    }
  }

  const handleDelete = async (
    id: number,
    event: MouseEvent<HTMLButtonElement>,
  ) => {
    event.stopPropagation()
    if (!window.confirm('Delete this conversation?')) return
    await deleteConversationById(id)
  }

  // Actions are keyed by the id of the assistant message that proposed them
  // (`AssistantAction.message_id` -- despite the name, this is the
  // role="assistant" message carrying the tool_calls, not any role="tool"
  // message; a single assistant message can propose several mutating calls,
  // hence a list). They render as cards right after that message; the
  // separate role="tool" reply message a resolved action produces is pure
  // plumbing for the model and is always hidden.
  const actionsByMessageId = new Map<number, AssistantAction[]>()
  actions.forEach((action) => {
    const list = actionsByMessageId.get(action.message_id) ?? []
    list.push(action)
    actionsByMessageId.set(action.message_id, list)
  })

  const activeConversation = conversations.find(
    (c) => c.id === activeConversationId,
  )

  // Oldest pending action first -- that's the one blocking every subsequent
  // turn (see backend/app/api/assistant.py::_has_pending_action), so it's
  // also the one "Review action" should jump to.
  const pendingAction = actions.find((a) => a.status === 'pending')

  const scrollToPendingAction = () => {
    if (pendingAction == null) return
    const el = transcriptRef.current?.querySelector(
      `[data-action-id="${pendingAction.id}"]`,
    )
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  return (
    <div
      className="assistant-panel"
      data-side={side}
      role="dialog"
      aria-label="Platform Assistant"
    >
      <div className="assistant-panel-header">
        <button
          type="button"
          className="assistant-switcher-toggle"
          onClick={() => setSwitcherOpen((prev) => !prev)}
        >
          <span className="assistant-panel-title">
            {activeConversation?.title || 'Platform Assistant'}
          </span>
          <span className="assistant-switcher-caret">
            {switcherOpen ? '▲' : '▼'}
          </span>
        </button>
        <button
          type="button"
          className="assistant-new-conversation"
          onClick={() => {
            startNewConversation()
            setSwitcherOpen(false)
          }}
          title="New conversation"
        >
          + New
        </button>
        <button
          type="button"
          className="assistant-settings-toggle"
          onClick={() => navigate('/assistant/settings')}
          aria-label="Assistant settings"
          title="Assistant settings"
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <path
              d="M12 15a3 3 0 100-6 3 3 0 000 6z"
              stroke="currentColor"
              strokeWidth="1.8"
            />
            <path
              d="M19.4 13a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V19a2 2 0 11-4 0v-.09a1.65 1.65 0 00-1-1.51 1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H4a2 2 0 110-4h.09a1.65 1.65 0 001.51-1 1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 112.83-2.83l.06.06a1.65 1.65 0 001.82.33h.02A1.65 1.65 0 0011 4.09V4a2 2 0 114 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 112.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82v.02c.27.63.86 1.06 1.51 1.09H20a2 2 0 110 4h-.09a1.65 1.65 0 00-1.51 1z"
              stroke="currentColor"
              strokeWidth="1.8"
            />
          </svg>
        </button>
      </div>

      {switcherOpen && (
        <div className="assistant-switcher-list">
          {conversationsLoading && conversations.length === 0 && (
            <div className="assistant-switcher-empty">Loading…</div>
          )}
          {!conversationsLoading && conversations.length === 0 && (
            <div className="assistant-switcher-empty">
              No conversations yet.
            </div>
          )}
          {conversations.map((conversation) => (
            <div
              key={conversation.id}
              className={`assistant-switcher-item${
                conversation.id === activeConversationId ? ' active' : ''
              }`}
              onClick={() => {
                selectConversation(conversation.id)
                setSwitcherOpen(false)
              }}
            >
              <span className="assistant-switcher-item-title">
                {conversation.title || `Conversation #${conversation.id}`}
              </span>
              <button
                type="button"
                className="assistant-switcher-item-delete"
                aria-label="Delete conversation"
                onClick={(event) => handleDelete(conversation.id, event)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="assistant-transcript" ref={transcriptRef}>
        {detailLoading && (
          <div className="assistant-transcript-status">Loading…</div>
        )}
        {detailError && (
          <div className="assistant-transcript-status assistant-error">
            {detailError}
          </div>
        )}
        {!detailLoading &&
          !detailError &&
          (activeConversationId == null || messages.length === 0) && (
            <div className="assistant-empty-state">
              <p className="assistant-empty-state-title">How can I help?</p>
              <p className="assistant-empty-state-subtitle">
                Ask about your cluster or the platform's own docs. Read-only
                lookups run right away; anything that changes something always
                waits for your approval first.
              </p>
              <div className="assistant-example-prompts">
                {EXAMPLE_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="assistant-example-chip"
                    onClick={() => sendContent(prompt)}
                    disabled={sending}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}
        {messages.map((message) => {
          if (message.role === 'tool') {
            // Tool messages are plumbing for the model, not user-facing.
            return null
          }
          const messageActions = actionsByMessageId.get(message.id) ?? []
          // An assistant message that only proposed tool calls has no text
          // of its own (content is null) — skip its placeholder bubble and
          // show only the action card(s) it proposed.
          const showBubble =
            messageActions.length === 0 || message.content != null
          return (
            <Fragment key={message.id}>
              {showBubble && (
                <div className="assistant-transcript-entry">
                  <AssistantMessageBubble message={message} />
                </div>
              )}
              {messageActions.map((action) => (
                <div
                  key={action.id}
                  className="assistant-transcript-entry"
                  data-action-id={action.id}
                >
                  <ActionApprovalCard action={action} />
                </div>
              ))}
            </Fragment>
          )
        })}
        {connectionState === 'broken' ? (
          <div
            className="assistant-connection-status assistant-connection-broken"
            role="alert"
          >
            <span className="assistant-connection-dot" />
            <span className="assistant-connection-text">
              Can't reach the assistant. Check your connection and try again.
            </span>
            <button
              type="button"
              className="assistant-connection-retry"
              onClick={handleManualRetry}
            >
              Retry
            </button>
          </div>
        ) : connectionState === 'reconnecting' ? (
          <div
            className="assistant-connection-status assistant-connection-reconnecting"
            aria-live="polite"
          >
            <span className="assistant-connection-dot" />
            <span className="assistant-connection-text">Reconnecting…</span>
          </div>
        ) : (
          busy && (
            <div
              className="assistant-typing-indicator"
              aria-label="Assistant is responding"
            >
              <span />
              <span />
              <span />
            </div>
          )
        )}
      </div>

      {pendingAction ? (
        <div className="assistant-composer-pending-notice">
          <span>Awaiting your approval on the action above.</span>
          <button
            type="button"
            className="assistant-composer-jump"
            onClick={scrollToPendingAction}
          >
            Review action
          </button>
        </div>
      ) : (
        <div className="assistant-composer">
          <textarea
            className="assistant-composer-input"
            placeholder="Ask the Platform Assistant…"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleKeyDown}
            rows={2}
          />
          {busy ? (
            <button
              type="button"
              className="assistant-composer-stop"
              onClick={handleStop}
              disabled={stopping}
            >
              {stopping ? 'Stopping…' : 'Stop'}
            </button>
          ) : (
            <button
              type="button"
              className="assistant-composer-send"
              onClick={handleSend}
              disabled={!draft.trim() || sending}
            >
              Send
            </button>
          )}
        </div>
      )}
    </div>
  )
}

export default AssistantPanel
