import { api } from './client'

export const getConfigBackupable = async () => {
  const { data } = await api.get('/api/config-backups/backupable')
  return data
}

export const getConfigBackups = async (appName: string | null = null) => {
  const { data } = await api.get('/api/config-backups', {
    params: appName ? { app_name: appName } : {},
  })
  return data
}

export const createConfigBackup = async (
  appName: string,
  targetId: number | null = null,
) => {
  const { data } = await api.post('/api/config-backups', {
    app_name: appName,
    target_id: targetId,
  })
  return data
}

export const deleteConfigBackup = async (backupId: number) => {
  const { data } = await api.delete(`/api/config-backups/${backupId}`)
  return data
}

export const downloadConfigBackup = async (
  backupId: number,
  fileName?: string,
): Promise<void> => {
  const response = await api.get(`/api/config-backups/${backupId}/download`, {
    responseType: 'blob',
  })
  const url = window.URL.createObjectURL(new Blob([response.data]))
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', fileName || `config-backup-${backupId}.yaml.gz`)
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
}

export const importConfigBackup = async (
  file: File,
  appName: string,
  targetId: number | null = null,
) => {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('app_name', appName)
  if (targetId != null) formData.append('target_id', String(targetId))
  const { data } = await api.post('/api/config-backups/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export const restoreConfigBackup = async (
  backupId: number,
  targetNamespace: string | null = null,
) => {
  const { data } = await api.post('/api/config-backups/restore', {
    backup_id: backupId,
    target_namespace: targetNamespace,
  })
  return data
}

export const getConfigBackupRestores = async () => {
  const { data } = await api.get('/api/config-backups/restores/all')
  return data
}
