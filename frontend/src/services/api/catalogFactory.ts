import {
  api,
  applyMainUiRouteOption,
  applyReinstallUpgradeOption,
} from './client'
import type {
  Catalog,
  DeploymentInfo,
  InstallOptions,
  Pod,
  PodDiagnosis,
} from '@/types/domain'

/** Base REST path for each catalog's per-component operations. */
export const CATALOG_BASE: Record<Catalog, string> = {
  components: '/api/components',
  'common-bs': '/api/common-bs/components',
  gateway: '/api/gateway/components',
  databases: '/api/databases',
}

function tailParams(
  tailLines: number,
  namespace: string | null,
): Record<string, unknown> {
  const params: Record<string, unknown> = { tail_lines: tailLines }
  if (namespace) params.namespace = namespace
  return params
}

function nsParams(namespace: string | null): Record<string, unknown> {
  return namespace ? { namespace } : {}
}

/**
 * Builds the operation set shared by every catalog (components, common-bs,
 * gateway, databases). The four catalogs differ only in their base path; their
 * per-component endpoints are otherwise identical, so this collapses what used
 * to be ~4x duplicated functions.
 */
export function makeCatalogApi(catalog: Catalog) {
  const base = CATALOG_BASE[catalog]
  const at = (name: string, suffix = '') => `${base}/${name}${suffix}`

  return {
    base,

    async getStatus(name: string) {
      const { data } = await api.get(at(name, '/status'))
      return data
    },

    async getVariables(name: string) {
      const { data } = await api.get(at(name, '/variables'))
      return data
    },

    async install(
      name: string,
      variables: Record<string, unknown> = {},
      options: InstallOptions = {},
    ) {
      const body: Record<string, unknown> = { variables }
      applyMainUiRouteOption(body, options)
      applyReinstallUpgradeOption(body, options)
      const { data } = await api.post(at(name, '/install'), body)
      return data
    },

    async uninstall(name: string, variables: Record<string, unknown> = {}) {
      const { data } = await api.post(at(name, '/uninstall'), variables)
      return data
    },

    async getDeploymentInfo(
      name: string,
      namespace: string | null = null,
    ): Promise<DeploymentInfo> {
      const { data } = await api.get(at(name, '/deployment'), {
        params: nsParams(namespace),
      })
      return data
    },

    async getInstallationLogs(name: string) {
      const { data } = await api.get(at(name, '/installation-logs'))
      return data
    },

    async getPodLogs(
      name: string,
      podName: string,
      namespace: string | null = null,
      tailLines = 100,
    ) {
      const { data } = await api.get(at(name, `/pods/${podName}/logs`), {
        params: tailParams(tailLines, namespace),
      })
      return data
    },

    async getPodDiagnosis(
      name: string,
      podName: string,
      namespace: string | null = null,
    ): Promise<PodDiagnosis> {
      const { data } = await api.get(at(name, `/pods/${podName}/diagnosis`), {
        params: nsParams(namespace),
      })
      return data
    },

    async setCredentialsUrl(name: string, url: string | null) {
      const { data } = await api.put(at(name, '/credentials-url'), { url })
      return data as {
        credentials_url: string | null
        credentials_url_source: string | null
      }
    },

    async getPodDescribe(
      name: string,
      podName: string,
      namespace: string | null = null,
    ) {
      const { data } = await api.get(at(name, `/pods/${podName}/describe`), {
        params: nsParams(namespace),
      })
      return data
    },

    async deletePod(
      name: string,
      podName: string,
      namespace: string | null = null,
    ) {
      const { data } = await api.delete(at(name, `/pods/${podName}`), {
        params: nsParams(namespace),
      })
      return data
    },

    async restart(name: string) {
      const { data } = await api.post(at(name, '/restart'))
      return data
    },

    async updateValues(name: string, valuesYaml: string) {
      const { data } = await api.put(at(name, '/values'), {
        values_yaml: valuesYaml,
      })
      return data
    },

    async clearInstallationState(name: string) {
      const { data } = await api.post(at(name, '/clear-installation-state'))
      return data
    },

    async ensureHttpRoute(name: string) {
      const { data } = await api.post(at(name, '/ensure-httproute'))
      return data
    },

    async getServices(name: string): Promise<unknown> {
      const { data } = await api.get(at(name, '/services'))
      return data
    },

    async getUrl(name: string): Promise<unknown> {
      const { data } = await api.get(at(name, '/url'))
      return data
    },
  }
}

export type { Pod }
