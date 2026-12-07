import { api } from './client'
import { makeCatalogApi } from './catalogFactory'
import type { CatalogComponent, InstallOptions } from '@/types/domain'

const c = makeCatalogApi('databases')
const base = c.base

export const getDatabases = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get(base)
  return data
}

export const getInstalledDatabases = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get(`${base}/installed`)
  return data
}

export const getDatabasesWithUI = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get(`${base}/with-ui`)
  return data
}

export const getDatabaseStatus = (name: string) => c.getStatus(name)
export const getDatabaseVariables = (name: string) => c.getVariables(name)

export const installDatabase = (
  name: string,
  variables: Record<string, unknown> = {},
  options: InstallOptions = {},
) => c.install(name, variables, options)

export const uninstallDatabase = (
  name: string,
  variables: Record<string, unknown> = {},
) => c.uninstall(name, variables)

export const clearDatabaseInstallationState = (name: string) =>
  c.clearInstallationState(name)

export const getDatabaseDeploymentInfo = (
  name: string,
  namespace: string | null = null,
) => c.getDeploymentInfo(name, namespace)

export const ensureDatabaseHttpRoute = (name: string) => c.ensureHttpRoute(name)

export const getDatabaseInstallationLogs = (name: string) =>
  c.getInstallationLogs(name)

export const getDatabasePodLogs = (
  name: string,
  podName: string,
  namespace: string | null = null,
  tailLines = 100,
) => c.getPodLogs(name, podName, namespace, tailLines)

export const getDatabasePodDescribe = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDescribe(name, podName, namespace)

export const deleteDatabasePod = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.deletePod(name, podName, namespace)

export const restartDatabase = (name: string) => c.restart(name)

export const updateDatabaseValues = (name: string, valuesYaml: string) =>
  c.updateValues(name, valuesYaml)

export const setDatabaseCredentialsUrl = (name: string, url: string | null) =>
  c.setCredentialsUrl(name, url)

export const getDatabasePodDiagnosis = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDiagnosis(name, podName, namespace)
