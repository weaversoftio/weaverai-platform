import { api } from './client'
import { makeCatalogApi } from './catalogFactory'
import type { CatalogComponent, InstallOptions } from '@/types/domain'

const c = makeCatalogApi('gateway')
const base = c.base

export const getGatewayComponents = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get(base)
  return data
}

export const getInstalledGatewayComponents = async (): Promise<
  CatalogComponent[]
> => {
  const { data } = await api.get(`${base}/installed`)
  return data
}

export const getGatewayComponentStatus = (name: string) => c.getStatus(name)
export const getGatewayComponentVariables = (name: string) =>
  c.getVariables(name)

export const installGatewayComponent = (
  name: string,
  variables: Record<string, unknown> = {},
  options: InstallOptions = {},
) => c.install(name, variables, options)

export const uninstallGatewayComponent = (
  name: string,
  variables: Record<string, unknown> = {},
) => c.uninstall(name, variables)

export const clearGatewayInstallationState = (name: string) =>
  c.clearInstallationState(name)

export const getGatewayComponentDeploymentInfo = (
  name: string,
  namespace: string | null = null,
) => c.getDeploymentInfo(name, namespace)

export const getGatewayInstallationLogs = (name: string) =>
  c.getInstallationLogs(name)

export const getGatewayPodLogs = (
  name: string,
  podName: string,
  namespace: string | null = null,
  tailLines = 100,
) => c.getPodLogs(name, podName, namespace, tailLines)

export const getGatewayPodDescribe = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDescribe(name, podName, namespace)

export const deleteGatewayPod = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.deletePod(name, podName, namespace)

export const restartGatewayComponent = (name: string) => c.restart(name)
export const getGatewayServices = (name: string) => c.getServices(name)
export const ensureGatewayHttpRoute = (name: string) => c.ensureHttpRoute(name)
export const getGatewayUrl = (name: string) => c.getUrl(name)

// Gateway is the one catalog whose values update accepts an auto_rollout flag.
export const updateGatewayComponentValues = async (
  name: string,
  valuesYaml: string,
  autoRollout = true,
) => {
  const { data } = await api.put(
    `${base}/${name}/values`,
    { values_yaml: valuesYaml },
    { params: { auto_rollout: autoRollout } },
  )
  return data
}

export const setGatewayCredentialsUrl = (name: string, url: string | null) =>
  c.setCredentialsUrl(name, url)

export const getGatewayPodDiagnosis = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDiagnosis(name, podName, namespace)
