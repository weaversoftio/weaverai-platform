import { api } from './client'
import { makeCatalogApi } from './catalogFactory'
import type { CatalogComponent, InstallOptions } from '@/types/domain'

const c = makeCatalogApi('components')

export const getComponents = async (params?: {
  category?: string
}): Promise<CatalogComponent[]> => {
  const { data } = await api.get('/api/components', { params })
  return data
}

export const getComponentsWithUI = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get('/api/components/with-ui')
  return data
}

export interface AppHealth {
  ready: number
  total: number
  failing: number
  level: 'green' | 'yellow' | 'red' | 'unknown'
  /** Why it is not green (top problem reason), e.g. ImagePullBackOff. */
  reason?: string | null
  namespace: string | null
}

/** Pod-based health for many apps in one call (server caches ~10 s). */
export const getComponentsHealth = async (
  names: string[],
): Promise<Record<string, AppHealth>> => {
  if (names.length === 0) return {}
  const { data } = await api.get('/api/components/health-summary', {
    params: { names: names.join(',') },
  })
  return data?.apps ?? {}
}

export const getComponentStatus = (name: string) => c.getStatus(name)
export const getComponentVariables = (name: string) => c.getVariables(name)
export const getComponentDeploymentInfo = (
  name: string,
  namespace: string | null = null,
) => c.getDeploymentInfo(name, namespace)

export const installComponent = (
  name: string,
  variables: Record<string, unknown> = {},
  options: InstallOptions = {},
) => c.install(name, variables, options)

export const uninstallComponent = (
  name: string,
  variables: Record<string, unknown> = {},
) => c.uninstall(name, variables)

export const getComponentInstallationLogs = (name: string) =>
  c.getInstallationLogs(name)

export const getComponentPodLogs = (
  name: string,
  podName: string,
  namespace: string | null = null,
  tailLines = 100,
) => c.getPodLogs(name, podName, namespace, tailLines)

export const getComponentPodDescribe = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDescribe(name, podName, namespace)

export const deleteComponentPod = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.deletePod(name, podName, namespace)

export const restartComponent = (name: string) => c.restart(name)

export const updateComponentValues = (name: string, valuesYaml: string) =>
  c.updateValues(name, valuesYaml)

export const ensureComponentHttpRoute = (name: string) =>
  c.ensureHttpRoute(name)

export const setComponentCredentialsUrl = (name: string, url: string | null) =>
  c.setCredentialsUrl(name, url)

export const getComponentPodDiagnosis = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDiagnosis(name, podName, namespace)
