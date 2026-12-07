import { api } from './client'
import { makeCatalogApi } from './catalogFactory'
import type { CatalogComponent, InstallOptions } from '@/types/domain'

const c = makeCatalogApi('common-bs')
const base = c.base

export const getCommonBsComponents = async (): Promise<CatalogComponent[]> => {
  const { data } = await api.get(base)
  return data
}

export const getInstalledCommonBsComponents = async (): Promise<
  CatalogComponent[]
> => {
  const { data } = await api.get(`${base}/installed`)
  return data
}

export const getCommonBsComponentStatus = (name: string) => c.getStatus(name)
export const getCommonBsComponentVariables = (name: string) =>
  c.getVariables(name)
export const getComponentServices = (name: string) => c.getServices(name)

export const getComponentsWithHttpRoute = async () => {
  const { data } = await api.get(`${base}/with-httproute`)
  return data
}

export const getComponentUrl = (name: string) => c.getUrl(name)
export const ensureServiceHttpRoute = (name: string) => c.ensureHttpRoute(name)

export const installCommonBsComponent = (
  name: string,
  variables: Record<string, unknown> = {},
  options: InstallOptions = {},
) => c.install(name, variables, options)

export const updateCommonBsMainUiRoute = async (
  name: string,
  main_ui_route: string,
) => {
  const { data } = await api.patch(`${base}/${name}/main-ui-route`, {
    main_ui_route: String(main_ui_route).trim(),
  })
  return data
}

export const uninstallCommonBsComponent = (
  name: string,
  variables: Record<string, unknown> = {},
) => c.uninstall(name, variables)

export const clearCommonBsInstallationState = (name: string) =>
  c.clearInstallationState(name)

export const getCommonBsComponentDeploymentInfo = (
  name: string,
  namespace: string | null = null,
) => c.getDeploymentInfo(name, namespace)

export const autoInstallAllCommonBsComponents = async () => {
  const { data } = await api.post(`${base}/auto-install-all`)
  return data
}

export const getCommonBsInstallationLogs = (name: string) =>
  c.getInstallationLogs(name)

export const getCommonBsPodLogs = (
  name: string,
  podName: string,
  namespace: string | null = null,
  tailLines = 100,
) => c.getPodLogs(name, podName, namespace, tailLines)

export const getCommonBsPodDescribe = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDescribe(name, podName, namespace)

export const deleteCommonBsPod = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.deletePod(name, podName, namespace)

export const restartCommonBsComponent = (name: string) => c.restart(name)

export const updateCommonBsComponentValues = (
  name: string,
  valuesYaml: string,
) => c.updateValues(name, valuesYaml)

export const setCommonBsCredentialsUrl = (name: string, url: string | null) =>
  c.setCredentialsUrl(name, url)

export const getCommonBsPodDiagnosis = (
  name: string,
  podName: string,
  namespace: string | null = null,
) => c.getPodDiagnosis(name, podName, namespace)
