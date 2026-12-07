import { api } from './client'
import type { Cluster } from '@/types/domain'

export const getClusters = async (): Promise<Cluster[]> => {
  const { data } = await api.get('/api/clusters')
  return data
}

export const getCurrentCluster = async (): Promise<Cluster | null> => {
  try {
    const { data } = await api.get('/api/clusters/current')
    return data
  } catch (error) {
    if (
      (error as { response?: { status?: number } })?.response?.status === 404
    ) {
      return null
    }
    throw error
  }
}

export const getClusterOverview = async () => {
  // Backend handles fast-fail/partial data for this endpoint.
  const { data } = await api.get('/api/clusters/current/overview')
  return data
}

export const getClusterOverviewSnapshot = async () => {
  const { data } = await api.get('/api/clusters/current/overview')
  return data
}

export const getClusterOverviewFast = async () => {
  const { data } = await api.get('/api/clusters/current/overview/fast')
  return data
}

export const getClusterOverviewSlow = async () => {
  const { data } = await api.get('/api/clusters/current/overview/slow')
  return data
}

export const getInfrastructureComponentPodLogs = async (
  componentName: string,
  podName: string,
  namespace = 'platform',
  tailLines = 500,
) => {
  const params = { tail_lines: tailLines, namespace }
  const { data } = await api.get(
    `/api/clusters/infrastructure/${componentName}/pods/${podName}/logs`,
    { params },
  )
  return data
}

export const getGatewayInfo = async () => {
  const { data } = await api.get('/api/clusters/gateway/info')
  return data
}

export const getHeadlampUrl = async () => {
  const { data } = await api.get('/api/clusters/headlamp/url')
  return data
}

export const testClusterConnection = async (apiUrl: string, token: string) => {
  const { data } = await api.post('/api/clusters/test', {
    api_url: apiUrl,
    token,
  })
  return data
}

export const createCluster = async (
  name: string,
  apiUrl: string,
  token: string,
) => {
  const { data } = await api.post('/api/clusters', {
    name,
    api_url: apiUrl,
    token,
  })
  return data
}

export const connectCluster = async (clusterId: number) => {
  const { data } = await api.put(`/api/clusters/${clusterId}/connect`)
  return data
}

export const getInfrastructureComponents = async () => {
  const { data } = await api.get('/api/clusters/infrastructure/components')
  return data
}

export const installInfrastructureComponents = async (
  componentNames: string[],
  variables: Record<string, unknown> | null = null,
) => {
  const payload: Record<string, unknown> = { component_names: componentNames }
  if (variables) {
    payload.variables = variables
  }
  const { data } = await api.post(
    '/api/clusters/infrastructure/components/install',
    payload,
  )
  return data
}

export const deleteCluster = async (clusterId: number) => {
  const { data } = await api.delete(`/api/clusters/${clusterId}`)
  return data
}
