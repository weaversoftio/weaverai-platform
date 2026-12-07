import { api } from './client'
import type { ManagementType } from '@/types/domain'

export const getManagementComponents = async () => {
  const { data } = await api.get('/api/management/components')
  return data
}

export const getComponentFiles = async (type: ManagementType, name: string) => {
  const { data } = await api.get(
    `/api/management/components/${type}/${name}/files`,
  )
  return data
}

export const getComponentFileContent = async (
  type: ManagementType,
  name: string,
  filename: string,
) => {
  const { data } = await api.get(
    `/api/management/components/${type}/${name}/files/${filename}`,
  )
  return data
}

export const updateComponentFile = async (
  type: ManagementType,
  name: string,
  filename: string,
  content: string,
) => {
  const { data } = await api.put(
    `/api/management/components/${type}/${name}/files/${filename}`,
    { content },
  )
  return data
}

export const rolloutComponentFileChange = async (
  type: ManagementType,
  name: string,
  filename: string,
  strategy: string,
  variables: Record<string, unknown> | null = null,
) => {
  const { data } = await api.post(
    `/api/management/components/${type}/${name}/files/${filename}/rollout`,
    { strategy, confirm: true, variables },
  )
  return data
}

export const uploadComponentFile = async (
  type: ManagementType,
  name: string,
  file: File,
  filename: string | null = null,
) => {
  const formData = new FormData()
  formData.append('file', file)
  if (filename) {
    formData.append('filename', filename)
  }
  const { data } = await api.post(
    `/api/management/components/${type}/${name}/files`,
    formData,
    { headers: { 'Content-Type': 'multipart/form-data' } },
  )
  return data
}

export const deleteComponentFile = async (
  type: ManagementType,
  name: string,
  filename: string,
) => {
  const { data } = await api.delete(
    `/api/management/components/${type}/${name}/files/${filename}`,
  )
  return data
}

export const createNewComponent = async (
  type: ManagementType,
  name: string,
) => {
  const { data } = await api.post(`/api/management/components/${type}`, {
    name,
  })
  return data
}

export const deleteComponent = async (type: ManagementType, name: string) => {
  const { data } = await api.delete(
    `/api/management/components/${type}/${name}`,
  )
  return data
}

// ---- User & Role management (admin) ----
export const listManagementRoles = async () => {
  const { data } = await api.get('/api/management/roles')
  return data
}

export const listManagementUsers = async () => {
  const { data } = await api.get('/api/management/users')
  return data
}

export const createManagementUser = async (
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post('/api/management/users', payload)
  return data
}

export const updateManagementUser = async (
  userId: number,
  payload: Record<string, unknown>,
) => {
  const { data } = await api.put(`/api/management/users/${userId}`, payload)
  return data
}

export const deleteManagementUser = async (userId: number) => {
  const { data } = await api.delete(`/api/management/users/${userId}`)
  return data
}

export const scanComponentImages = async (
  type: ManagementType,
  name: string,
) => {
  const { data } = await api.get(
    `/api/management/components/${type}/${name}/images`,
  )
  return data
}

export const pushImageToRegistry = async (formData: FormData) => {
  const { data } = await api.post('/api/management/images/push', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 1200000,
  })
  return data
}

export const previewImageUpdate = async (
  type: ManagementType,
  name: string,
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post(
    `/api/management/components/${type}/${name}/images/preview-update`,
    payload,
  )
  return data
}

export const applyImageUpdate = async (
  type: ManagementType,
  name: string,
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post(
    `/api/management/components/${type}/${name}/images/apply-update`,
    payload,
  )
  return data
}

// ---- Platform settings (admin) ----
export type PlatformSettingsUpdate = {
  default_namespace: string
  gallery_ephemeral_bucket?: string
  gallery_ephemeral_endpoint?: string
  gallery_ephemeral_public_endpoint?: string
  gallery_ephemeral_region?: string
  gallery_ephemeral_access_key?: string
  gallery_ephemeral_secret_key?: string
  gallery_import_image?: string
  gallery_import_image_pull_policy?: string
  gallery_import_cpu_request?: string
  gallery_import_cpu_limit?: string
  gallery_import_memory_request?: string
  gallery_import_memory_limit?: string
  gallery_import_ttl_seconds?: number | null
  gallery_import_pod_template_yaml?: string
  gallery_import_script?: string
  gallery_import_keep_overlay_command?: boolean
  gallery_ctr_image?: string
  gallery_ctr_image_pull_policy?:
    '' | 'IfNotPresent' | 'Always' | 'Never' | string
  gallery_vllm_source_image?: string
  gallery_vllm_cpu_source_image?: string
}

export type PlatformSettings = PlatformSettingsUpdate & {
  gallery_ephemeral_secret_key_configured?: boolean
  gallery_import_default_script?: string
  gallery_ctr_default_image?: string
  gallery_vllm_default_source_image?: string
  gallery_vllm_default_cpu_source_image?: string
}

export const getPlatformSettings = async (): Promise<PlatformSettings> => {
  const { data } = await api.get('/api/management/platform-settings')
  return data
}

export const updatePlatformSettings = async (
  payload: PlatformSettingsUpdate,
): Promise<PlatformSettings> => {
  const { data } = await api.put('/api/management/platform-settings', payload)
  return data
}

export const testGalleryEphemeralConnection = async (payload: {
  gallery_ephemeral_bucket?: string
  gallery_ephemeral_endpoint?: string
  gallery_ephemeral_region?: string
  gallery_ephemeral_access_key?: string
  gallery_ephemeral_secret_key?: string
}) => {
  const { data } = await api.post(
    '/api/management/platform-settings/test-gallery-ephemeral',
    payload,
  )
  return data
}
