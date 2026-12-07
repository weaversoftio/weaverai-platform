import { api } from './client'

export interface VolumeInfo {
  name: string
  namespace: string
  release: string | null
  size: string | null
  status: string | null
  storage_class: string | null
  /** ISO timestamp with a timezone. */
  created_at: string | null
  /** Running pods that still mount this volume. */
  in_use_by: string[]
}

export interface AppVolumes {
  app: string
  release: string
  namespace: string
  volumes: VolumeInfo[]
}

/** Data volumes (PVCs) of an app, kept after uninstall too (admin-only). */
export const getAppVolumes = async (name: string): Promise<AppVolumes> => {
  const { data } = await api.get(
    `/api/storage/apps/${encodeURIComponent(name)}`,
  )
  return data
}

/** Volumes of Helm releases that are no longer installed and that no pod mounts. */
export const getUnusedVolumes = async (): Promise<VolumeInfo[]> => {
  const { data } = await api.get('/api/storage/unused')
  return data.volumes ?? []
}

/** Delete a volume nothing mounts. The data is gone for good. */
export const deleteVolume = async (
  namespace: string,
  name: string,
): Promise<void> => {
  await api.delete(
    `/api/storage/pvcs/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}`,
  )
}
