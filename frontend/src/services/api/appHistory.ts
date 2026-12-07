import { api } from './client'

export type AppHistoryAction = 'install' | 'upgrade' | 'restart' | 'uninstall'
export type AppHistoryVia = 'ui' | 'apppilot' | 'assistant' | 'mcp' | 'unknown'

export interface AppHistoryEvent {
  id: number | string
  app_name: string
  kind: string
  action: AppHistoryAction
  actor: string | null
  actor_role: string | null
  via: AppHistoryVia
  image_repo: string | null
  image_tag: string | null
  chart_version: string | null
  /** ISO timestamp without a timezone; the server stores UTC. */
  created_at: string
}

export interface AppHistoryResponse {
  app_name: string
  events: AppHistoryEvent[]
}

/** Recorded install/upgrade/restart/uninstall events for an app (admin-only). */
export const getAppHistory = async (
  name: string,
  limit = 50,
): Promise<AppHistoryResponse> => {
  const { data } = await api.get(
    `/api/components/${encodeURIComponent(name)}/history`,
    { params: { limit } },
  )
  return data
}
