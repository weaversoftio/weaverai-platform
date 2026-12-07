import { api, API_BASE_URL, getAccessToken } from './client'
import type {
  AssistantAction,
  AssistantConversation,
  AssistantConversationDetail,
  AssistantMessage,
  AssistantSettings,
  AssistantSkillEnablement,
  AssistantStreamEvent,
  AssistantTask,
  AssistantToolCatalog,
} from '@/types/domain'

/** Deployed LiteLLM models. The gateway may not be installed (502) — callers
 * should treat that as "no models configured yet", not a hard error. */
export const listModels = async (): Promise<{
  models: Array<Record<string, unknown>>
}> => {
  const { data } = await api.get('/api/assistant/models')
  return data
}

export const getSettings = async (): Promise<AssistantSettings> => {
  const { data } = await api.get('/api/assistant/settings')
  return data
}

export const updateSettings = async (body: {
  model_name?: string | null
  system_prompt_extra?: string | null
  api_base?: string | null
  api_key?: string
  /** Omitted = don't touch; present = full replace of the whole map. */
  tool_domain_overrides?: Record<string, boolean>
  tool_overrides?: Record<string, boolean>
  mcp_store_enabled?: boolean
}): Promise<AssistantSettings> => {
  const { data } = await api.put('/api/assistant/settings', body)
  return data
}

/** Powers the Tool Domains tab and the setup wizard's domain picker. */
export const getToolCatalog = async (): Promise<AssistantToolCatalog> => {
  const { data } = await api.get('/api/assistant/tool-catalog')
  return data
}

/** Every known skill (not just enabled ones) — returns `[]` gracefully when
 * Agent Skills isn't enabled on this platform. */
export const getSkillsAllowlist = async (): Promise<
  AssistantSkillEnablement[]
> => {
  const { data } = await api.get('/api/assistant/skills')
  return data
}

/** Full replace of the *enabled* set — pass the complete list of skill names
 * that should end up enabled, not a delta. */
export const updateSkillsAllowlist = async (
  skillNames: string[],
): Promise<AssistantSkillEnablement[]> => {
  const { data } = await api.put('/api/assistant/skills', {
    skill_names: skillNames,
  })
  return data
}

export const listConversations = async (): Promise<AssistantConversation[]> => {
  const { data } = await api.get('/api/assistant/conversations')
  return data
}

export const createConversation = async (): Promise<AssistantConversation> => {
  const { data } = await api.post('/api/assistant/conversations', {})
  return data
}

export const getConversation = async (
  conversationId: number,
): Promise<AssistantConversationDetail> => {
  const { data } = await api.get(
    `/api/assistant/conversations/${conversationId}`,
  )
  return data
}

export const deleteConversation = async (
  conversationId: number,
): Promise<{ success: true }> => {
  const { data } = await api.delete(
    `/api/assistant/conversations/${conversationId}`,
  )
  return data
}

export const postMessage = async (
  conversationId: number,
  content: string,
): Promise<AssistantMessage> => {
  const { data } = await api.post(
    `/api/assistant/conversations/${conversationId}/messages`,
    { content },
  )
  return data
}

/** Requests that the in-flight turn (if any) stop at its next checkpoint —
 * best-effort/cooperative, see backend `assistant_service._check_and_clear_stop`. */
export const stopConversation = async (
  conversationId: number,
): Promise<AssistantConversation> => {
  const { data } = await api.post(
    `/api/assistant/conversations/${conversationId}/stop`,
  )
  return data
}

export const approveAction = async (
  actionId: number,
): Promise<AssistantAction> => {
  const { data } = await api.post(`/api/assistant/actions/${actionId}/approve`)
  return data
}

export const rejectAction = async (
  actionId: number,
): Promise<AssistantAction> => {
  const { data } = await api.post(`/api/assistant/actions/${actionId}/reject`)
  return data
}

/**
 * SSE stream of real-time conversation updates (new/updated messages and
 * actions). Returns the EventSource so the caller can manage its lifecycle —
 * unlike `subscribeToInstallation`, there's no terminal event type here to
 * auto-close on; the caller decides when to close/reconnect (e.g. on
 * unmount, conversation switch, or after an `idle` event / connection error).
 */
export const subscribeToConversation = (
  conversationId: number,
  onEvent: (event: AssistantStreamEvent) => void,
  onError: ((error: unknown) => void) | null = null,
): EventSource => {
  const token = getAccessToken()
  const url = token
    ? `${API_BASE_URL}/api/assistant/conversations/${conversationId}/stream?access_token=${encodeURIComponent(token)}`
    : `${API_BASE_URL}/api/assistant/conversations/${conversationId}/stream`

  const eventSource = new EventSource(url)

  eventSource.onmessage = (event) => {
    try {
      const data: AssistantStreamEvent = JSON.parse(event.data)
      onEvent(data)
    } catch (error) {
      console.error('Error parsing assistant SSE message:', error)
      onError?.(error)
    }
  }

  eventSource.onerror = (error) => {
    console.error('Assistant SSE connection error:', error)
    onError?.(error)
  }

  return eventSource
}

// --- standing background tasks ---------------------------------------------

export const listAssistantTasks = async (): Promise<AssistantTask[]> => {
  const { data } = await api.get('/api/assistant/tasks')
  return data.tasks
}

export const createAssistantTask = async (body: {
  name: string
  prompt: string
  interval_seconds: number
}): Promise<AssistantTask> => {
  const { data } = await api.post('/api/assistant/tasks', body)
  return data
}

/** Partial update -- `enabled` toggling is how pause/resume works, there's no
 * separate endpoint for it. */
export const updateAssistantTask = async (
  taskId: number,
  body: {
    name?: string
    prompt?: string
    interval_seconds?: number
    enabled?: boolean
  },
): Promise<AssistantTask> => {
  const { data } = await api.put(`/api/assistant/tasks/${taskId}`, body)
  return data
}

export const deleteAssistantTask = async (
  taskId: number,
): Promise<{ success: true }> => {
  const { data } = await api.delete(`/api/assistant/tasks/${taskId}`)
  return data
}
