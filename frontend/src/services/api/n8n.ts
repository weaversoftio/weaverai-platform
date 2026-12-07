import { api } from './client'
import type { N8nInstance } from '@/types/domain'

/**
 * n8n instance settings only (credential/base-url configuration) -- mirrors
 * `skills.ts`'s Open WebUI instance-settings shape (`listOwuiInstances`/
 * `upsertOwuiInstance`). Workflow/execution CRUD is assistant-tool-driven
 * (`n8n_*` MCP tools), not a dedicated frontend surface -- see
 * `backend/app/api/n8n.py` for those sub-routes.
 */

export const listN8nInstances = () =>
  api.get<N8nInstance[]>('/api/n8n/instances').then((r) => r.data)

/** Upsert-by-`name` (defaults to `"n8n"`, matching the backend's default).
 * `api_key` is write-only -- the backend never returns it back. */
export const upsertN8nInstance = (body: {
  name?: string
  base_url?: string | null
  namespace?: string | null
  api_key?: string
}) => api.post<N8nInstance>('/api/n8n/instances', body).then((r) => r.data)
