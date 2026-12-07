import { api } from './client'
import type { GpuResourcesResponse } from '@/types/domain'

export const getGpuOperatorStatus = async () => {
  const { data } = await api.get('/api/gpu-operator/status')
  return data
}

export const installGpuOperator = async (
  variables: Record<string, unknown> = {},
) => {
  const { data } = await api.post('/api/gpu-operator/install', { variables })
  return data
}

export const uninstallGpuOperator = async () => {
  const { data } = await api.post('/api/gpu-operator/uninstall')
  return data
}

export const getGpuResources = async (): Promise<GpuResourcesResponse> => {
  const { data } = await api.get('/api/gpu-operator/resources')
  return data
}

export const getGpuMigCapabilities = async () => {
  const { data } = await api.get('/api/gpu-operator/mig/capabilities')
  return data
}

export const getGpuOperatorConfig = async () => {
  const { data } = await api.get('/api/gpu-operator/config')
  return data
}

export const updateGpuOperatorConfig = async (
  config: Record<string, unknown>,
) => {
  const { data } = await api.put('/api/gpu-operator/config', config)
  return data
}

export const applyGpuOperatorConfig = async () => {
  const { data } = await api.post('/api/gpu-operator/apply')
  return data
}

export const getGpuOperatorValues = async () => {
  const { data } = await api.get('/api/gpu-operator/values')
  return data
}

export const updateGpuOperatorValues = async (valuesYaml: string) => {
  const { data } = await api.put('/api/gpu-operator/values', {
    values_yaml: valuesYaml,
  })
  return data
}

export const getGpuOperatorInstallationLogs = async () => {
  const { data } = await api.get('/api/gpu-operator/installation-logs')
  return data
}
