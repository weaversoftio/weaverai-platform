import { api } from './client'
import type {
  OwuiInstance,
  Skill,
  SkillAttachment,
  SkillBridgeStatus,
  SkillDetail,
  SkillFileContent,
  SkillFileEntry,
  SkillMarketplaceEntry,
  SkillMarketplaceStatus,
  SkillPreview,
  SkillSource,
  SkillVersionItem,
} from '@/types/domain'

/**
 * The axios instance has a 10-minute global timeout, which is right for
 * uploads and wrong for anything the UI blocks on: a black-holed git fetch
 * would spin for ten minutes before the offline state appears.
 */
const QUICK = 15000
const UPLOAD = 600000

// --- installed skills ------------------------------------------------------

export const listSkills = (params: { q?: string; tag?: string } = {}) =>
  api.get<Skill[]>('/api/skills', { params }).then((r) => r.data)

export const getSkill = (name: string) =>
  api.get<SkillDetail>(`/api/skills/${encodeURIComponent(name)}`).then((r) => r.data)

export const getSkillVersions = (name: string) =>
  api
    .get<SkillVersionItem[]>(`/api/skills/${encodeURIComponent(name)}/versions`)
    .then((r) => r.data)

export const getSkillTree = (name: string, version?: string) =>
  api
    .get<SkillFileEntry[]>(`/api/skills/${encodeURIComponent(name)}/tree`, {
      params: version ? { version } : undefined,
    })
    .then((r) => r.data)

export const getSkillFile = (name: string, path: string, version?: string) =>
  api
    .get<SkillFileContent>(`/api/skills/${encodeURIComponent(name)}/file`, {
      params: version ? { path, version } : { path },
    })
    .then((r) => r.data)

export const updateSkillOverlay = (name: string, overlay: Record<string, unknown>) =>
  api
    .patch<SkillDetail>(`/api/skills/${encodeURIComponent(name)}`, { overlay })
    .then((r) => r.data)

export const deleteSkill = (name: string) =>
  api.delete(`/api/skills/${encodeURIComponent(name)}`).then((r) => r.data)

export const deleteSkillVersion = (name: string, version: string) =>
  api
    .delete(`/api/skills/${encodeURIComponent(name)}/${encodeURIComponent(version)}`)
    .then((r) => r.data)

// --- upload (two-step: stage + review, then publish) -----------------------

export const previewSkillUpload = (file: File) => {
  const fd = new FormData()
  fd.append('file', file)
  return api
    .post<SkillPreview>('/api/skills/upload', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: UPLOAD,
    })
    .then((r) => r.data)
}

export const importSkill = (body: {
  staging_token: string
  name?: string
  version?: string
  overlay?: Record<string, unknown>
}) => api.post<SkillDetail>('/api/skills/import', body).then((r) => r.data)

// --- marketplace -----------------------------------------------------------

export const getMarketplaceStatus = () =>
  api
    .get<SkillMarketplaceStatus>('/api/skills/marketplace/status', { timeout: QUICK })
    .then((r) => r.data)

export const listSkillSources = () =>
  api.get<SkillSource[]>('/api/skills/marketplace/repos').then((r) => r.data)

export const createSkillSource = (body: {
  name: string
  repo_url: string
  provider?: string
  ref?: string
  subdir?: string | null
}) => api.post<SkillSource>('/api/skills/marketplace/repos', body).then((r) => r.data)

export const updateSkillSource = (
  id: number,
  body: { name?: string; ref?: string; subdir?: string | null; enabled?: boolean },
) => api.patch<SkillSource>(`/api/skills/marketplace/repos/${id}`, body).then((r) => r.data)

export const deleteSkillSource = (id: number) =>
  api.delete(`/api/skills/marketplace/repos/${id}`).then((r) => r.data)

export const browseSkillSource = (id: number, refresh = false) =>
  api
    .get<SkillMarketplaceEntry[]>(`/api/skills/marketplace/repos/${id}/skills`, {
      params: { refresh },
      timeout: QUICK * 4,
    })
    .then((r) => r.data)

export const previewMarketplaceSkill = (source_id: number, path: string) =>
  api
    .post<SkillPreview>(
      '/api/skills/marketplace/preview',
      { source_id, path },
      { timeout: QUICK * 4 },
    )
    .then((r) => r.data)

// --- Open WebUI bridge -----------------------------------------------------

export const getBridgeStatus = () =>
  api.get<SkillBridgeStatus>('/api/skills/bridge/status', { timeout: QUICK }).then((r) => r.data)

export const listOwuiInstances = () =>
  api.get<OwuiInstance[]>('/api/skills/instances').then((r) => r.data)

export const upsertOwuiInstance = (body: {
  name?: string
  base_url?: string | null
  namespace?: string | null
  api_key?: string
}) => api.post<OwuiInstance>('/api/skills/instances', body).then((r) => r.data)

export const syncOwuiTool = (id: number) =>
  api.post<OwuiInstance>(`/api/skills/instances/${id}/sync-tool`).then((r) => r.data)

export const removeOwuiTool = (id: number) =>
  api.delete<OwuiInstance>(`/api/skills/instances/${id}/tool`).then((r) => r.data)

export const listInstanceAttachments = (id: number) =>
  api.get<SkillAttachment[]>(`/api/skills/instances/${id}/attachments`).then((r) => r.data)

export const attachSkill = (id: number, skill_name: string, pinned_version?: string | null) =>
  api
    .post<SkillAttachment>(`/api/skills/instances/${id}/attachments`, {
      skill_name,
      pinned_version: pinned_version || null,
    })
    .then((r) => r.data)

export const detachSkill = (id: number, skillName: string) =>
  api
    .delete(`/api/skills/instances/${id}/attachments/${encodeURIComponent(skillName)}`)
    .then((r) => r.data)
