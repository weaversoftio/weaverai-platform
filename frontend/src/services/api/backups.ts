import { api } from './client'
import type {
  AppBackup,
  BackupSchedule,
  BackupTarget,
  RestoreJob,
} from '@/types/domain'

export const getBackupCapabilities = async () => {
  const { data } = await api.get('/api/backups/capabilities')
  return data
}

export const installVelero = async () => {
  const { data } = await api.post('/api/backups/install-velero')
  return data
}

export const getBackups = async (): Promise<AppBackup[]> => {
  const { data } = await api.get('/api/backups')
  return data
}

export const createBackup = async (
  appName: string,
  mode = 'fs',
  targetId: number | null = null,
) => {
  const { data } = await api.post('/api/backups', {
    app_name: appName,
    mode,
    target_id: targetId,
  })
  return data
}

export const getBackup = async (backupId: number): Promise<AppBackup> => {
  const { data } = await api.get(`/api/backups/${backupId}`)
  return data
}

export const deleteBackup = async (backupId: number) => {
  const { data } = await api.delete(`/api/backups/${backupId}`)
  return data
}

export const downloadBackup = async (
  backupId: number,
  veleroName?: string,
): Promise<void> => {
  const response = await api.get(`/api/backups/${backupId}/download`, {
    responseType: 'blob',
  })
  const url = window.URL.createObjectURL(new Blob([response.data]))
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', `${veleroName || 'backup'}.weaverbackup`)
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
}

export const importBackup = async (
  file: File,
  appName = 'imported',
  targetId: number | null = null,
) => {
  const formData = new FormData()
  formData.append('file', file)
  const params: Record<string, unknown> = { app_name: appName }
  if (targetId != null) params.target_id = targetId
  const { data } = await api.post('/api/backups/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    params,
  })
  return data
}

export const getBackupSchedules = async (): Promise<BackupSchedule[]> => {
  const { data } = await api.get('/api/backups/schedules')
  return data
}

export const createBackupSchedule = async (
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post('/api/backups/schedules', payload)
  return data
}

export const updateBackupSchedule = async (
  scheduleId: number,
  payload: Record<string, unknown>,
) => {
  const { data } = await api.put(
    `/api/backups/schedules/${scheduleId}`,
    payload,
  )
  return data
}

export const deleteBackupSchedule = async (scheduleId: number) => {
  const { data } = await api.delete(`/api/backups/schedules/${scheduleId}`)
  return data
}

export const getBackupTargets = async (): Promise<BackupTarget[]> => {
  const { data } = await api.get('/api/backups/targets')
  return data
}

export const createBackupTarget = async (payload: Record<string, unknown>) => {
  const { data } = await api.post('/api/backups/targets', payload)
  return data
}

export const updateBackupTarget = async (
  targetId: number,
  payload: Record<string, unknown>,
) => {
  const { data } = await api.put(`/api/backups/targets/${targetId}`, payload)
  return data
}

export const deleteBackupTarget = async (targetId: number) => {
  const { data } = await api.delete(`/api/backups/targets/${targetId}`)
  return data
}

export const getRestores = async (): Promise<RestoreJob[]> => {
  const { data } = await api.get('/api/restores')
  return data
}

export const createRestore = async (payload: Record<string, unknown>) => {
  const { data } = await api.post('/api/restores', payload)
  return data
}
