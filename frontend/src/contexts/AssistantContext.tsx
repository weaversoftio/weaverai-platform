import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useFeatures } from './FeaturesContext'
import { useAuth } from '@/auth/AuthContext'
import {
  createConversation,
  deleteConversation as apiDeleteConversation,
  listConversations,
} from '@/services/api'
import type { AssistantConversation } from '@/types/domain'
import AssistantBubble from '../components/AssistantWidget/AssistantBubble'

interface AssistantContextValue {
  /** Both gates combined — widget must not render/fetch when this is false. */
  enabled: boolean
  isOpen: boolean
  open: () => void
  close: () => void
  toggle: () => void
  conversations: AssistantConversation[]
  conversationsLoading: boolean
  activeConversationId: number | null
  selectConversation: (id: number) => void
  startNewConversation: () => Promise<AssistantConversation | null>
  refreshConversations: () => Promise<void>
  deleteConversationById: (id: number) => Promise<void>
  /** Open the assistant on a fresh conversation and send `question` into it. */
  askAssistant: (question: string) => void
  /** A question waiting for the panel to send it (consumed once). */
  pendingQuestion: string | null
  clearPendingQuestion: () => void
}

const noop = () => {}
const noopAsync = async () => {}
const noopAsyncNull = async () => null

const AssistantContext = createContext<AssistantContextValue>({
  enabled: false,
  isOpen: false,
  open: noop,
  close: noop,
  toggle: noop,
  conversations: [],
  conversationsLoading: false,
  activeConversationId: null,
  selectConversation: noop,
  startNewConversation: noopAsyncNull,
  refreshConversations: noopAsync,
  deleteConversationById: noopAsync,
  askAssistant: noop,
  pendingQuestion: null,
  clearPendingQuestion: noop,
})

export function AssistantProvider({ children }: { children: ReactNode }) {
  const { assistantEnabled } = useFeatures()
  const { isAdmin } = useAuth()
  const enabled = assistantEnabled && isAdmin

  const [isOpen, setIsOpen] = useState(false)
  const [conversations, setConversations] = useState<AssistantConversation[]>(
    [],
  )
  const [conversationsLoading, setConversationsLoading] = useState(false)
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null)
  // Conversations created in this session: a list fetch that started before
  // they existed must not drop them or switch away from them.
  const createdIdsRef = useRef<Set<number>>(new Set())
  const [activeConversationId, setActiveConversationId] = useState<
    number | null
  >(null)

  const refreshConversations = useCallback(async () => {
    if (!enabled) return
    setConversationsLoading(true)
    try {
      const data = await listConversations()
      setConversations((prev) => [
        ...prev.filter(
          (c) =>
            createdIdsRef.current.has(c.id) && !data.some((d) => d.id === c.id),
        ),
        ...data,
      ])
      setActiveConversationId((prev) => {
        if (
          prev != null &&
          (data.some((c) => c.id === prev) || createdIdsRef.current.has(prev))
        ) {
          return prev
        }
        return data.length > 0 ? data[0].id : null
      })
    } catch (error) {
      console.error('Failed to load assistant conversations:', error)
    } finally {
      setConversationsLoading(false)
    }
  }, [enabled])

  const open = useCallback(() => {
    if (!enabled) return
    setIsOpen(true)
  }, [enabled])

  const close = useCallback(() => setIsOpen(false), [])

  const toggle = useCallback(() => {
    if (!enabled) return
    setIsOpen((prev) => !prev)
  }, [enabled])

  const askAssistant = useCallback(
    (question: string) => {
      if (!enabled || !question.trim()) return
      // No active conversation: the panel creates a fresh one when it sends.
      setActiveConversationId(null)
      setPendingQuestion(question)
      setIsOpen(true)
    },
    [enabled],
  )

  const clearPendingQuestion = useCallback(() => setPendingQuestion(null), [])

  const selectConversation = useCallback((id: number) => {
    setActiveConversationId(id)
  }, [])

  const startNewConversation = useCallback(async () => {
    if (!enabled) return null
    const created = await createConversation()
    createdIdsRef.current.add(created.id)
    setConversations((prev) => [created, ...prev])
    setActiveConversationId(created.id)
    return created
  }, [enabled])

  const deleteConversationById = useCallback(
    async (id: number) => {
      if (!enabled) return
      await apiDeleteConversation(id)
      setConversations((prev) => {
        const next = prev.filter((c) => c.id !== id)
        setActiveConversationId((prevActive) =>
          prevActive === id
            ? next.length > 0
              ? next[0].id
              : null
            : prevActive,
        )
        return next
      })
    },
    [enabled],
  )

  // Fetch the conversation list once the gate opens up (e.g. the widget is
  // opened for the first time) — never before, to avoid firing admin-only
  // requests for viewers/when the flag is off.
  useEffect(() => {
    if (!enabled || !isOpen) return
    if (conversations.length === 0 && !conversationsLoading) {
      refreshConversations()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, isOpen])

  // Gate flipping off (e.g. logout) should reset all local state.
  useEffect(() => {
    if (!enabled) {
      setIsOpen(false)
      setConversations([])
      setActiveConversationId(null)
      setPendingQuestion(null)
    }
  }, [enabled])

  return (
    <AssistantContext.Provider
      value={{
        enabled,
        isOpen,
        open,
        close,
        toggle,
        conversations,
        conversationsLoading,
        activeConversationId,
        selectConversation,
        startNewConversation,
        refreshConversations,
        deleteConversationById,
        askAssistant,
        pendingQuestion,
        clearPendingQuestion,
      }}
    >
      {children}
      {enabled && <AssistantBubble />}
    </AssistantContext.Provider>
  )
}

export function useAssistant(): AssistantContextValue {
  return useContext(AssistantContext)
}
