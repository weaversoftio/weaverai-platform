import { api } from './client'

export const previewAppsBundle = async (file: File) => {
  const fd = new FormData()
  fd.append('file', file)
  const { data } = await api.post('/api/apps-bundle/preview', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 600000,
  })
  return data
}

export interface ApplyAppsBundleOptions {
  registryHost?: string
  registryUser?: string
  registryPassword?: string
  destTlsVerify?: boolean
  oldRegistryPrefix?: string
  pushImages?: boolean
  syncCatalog?: boolean
  rewriteImages?: boolean
  selectedPaths?: string[]
}

export const applyAppsBundle = async (
  file: File,
  options: ApplyAppsBundleOptions = {},
) => {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('registry_host', options.registryHost || '')
  fd.append('registry_user', options.registryUser || '')
  fd.append('registry_password', options.registryPassword || '')
  fd.append(
    'dest_tls_verify',
    options.destTlsVerify === false ? 'false' : 'true',
  )
  fd.append(
    'old_registry_prefix',
    options.oldRegistryPrefix || 'weaverai-registry.local',
  )
  fd.append('push_images', options.pushImages === false ? 'false' : 'true')
  fd.append('sync_catalog', options.syncCatalog === false ? 'false' : 'true')
  fd.append(
    'rewrite_images',
    options.rewriteImages === false ? 'false' : 'true',
  )
  if (options.selectedPaths && options.selectedPaths.length > 0) {
    fd.append('selected_paths_json', JSON.stringify(options.selectedPaths))
  }
  const { data } = await api.post('/api/apps-bundle/apply', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 600000,
  })
  return data
}
