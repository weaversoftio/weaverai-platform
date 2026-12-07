import { api } from './client'

export type FeedbackType = 'bug' | 'idea' | 'question'
export type FeedbackStatus = 'new' | 'replied' | 'closed'

export interface FeedbackPayload {
  type: FeedbackType
  message: string
  reply_email: string
  context?: { page: string; version: string; browser: string }
}

export interface FeedbackItem {
  id: number
  type: FeedbackType
  message: string
  username: string
  role: string
  reply_email: string
  context: { page?: string; version?: string; browser?: string } | null
  status: FeedbackStatus
  email_sent: boolean
  /** ISO timestamp without a timezone; the server stores UTC. */
  created_at: string
}

export const submitFeedback = async (
  payload: FeedbackPayload,
): Promise<void> => {
  await api.post('/api/feedback', payload)
}

/** Admin only. */
export const listFeedback = async (
  status?: FeedbackStatus,
  limit = 500,
): Promise<FeedbackItem[]> => {
  const { data } = await api.get('/api/feedback', {
    params: { limit, ...(status ? { status } : {}) },
  })
  return data.items ?? []
}

/** Admin only. */
export const setFeedbackStatus = async (
  id: number,
  status: FeedbackStatus,
): Promise<FeedbackItem> => {
  const { data } = await api.patch(`/api/feedback/${id}`, { status })
  return data
}
