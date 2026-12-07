import { api } from './api'

export interface McpRegistryInstallOption {
  source_type: string
  transport?: string | null
  installable: boolean
  reason?: string | null
}

export interface McpRegistryServer {
  server_name: string
  description?: string | null
  version?: string | null
  repository_url?: string | null
  website_url?: string | null
  suggested_name: string
  options: McpRegistryInstallOption[]
}

export interface McpRegistrySearchResponse {
  servers: McpRegistryServer[]
  next_cursor?: string | null
}

export interface McpRegistryImportRequest {
  server_name: string
  version?: string
  option_index: number
  name?: string
  auto_install?: boolean
}

export const listMcp = () => api.get('/api/mcp').then((r) => r.data)
export const getMcp = (name: string) =>
  api.get(`/api/mcp/${name}`).then((r) => r.data)
export const getMcpVersions = (name: string) =>
  api.get(`/api/mcp/${name}/versions`).then((r) => r.data)
export const getMcpInstalled = () =>
  api.get('/api/mcp/installed').then((r) => r.data)
export const installMcp = (name: string) =>
  api.post(`/api/mcp/${name}/install`).then((r) => r.data)
export const uninstallMcp = (name: string) =>
  api.post(`/api/mcp/${name}/uninstall`).then((r) => r.data)
export const refreshMcpTools = (name: string) =>
  api.post(`/api/mcp/${name}/refresh-tools`).then((r) => r.data)
export const getMcpAudit = (name: string, limit = 100) =>
  api.get(`/api/mcp/${name}/audit`, { params: { limit } }).then((r) => r.data)
export const publishMcp = (body: Record<string, unknown>) =>
  api.post('/api/mcp/publish', body).then((r) => r.data)
export const publishMcpExternal = (body: Record<string, unknown>) =>
  api.post('/api/mcp/publish-external', body).then((r) => r.data)
export const deleteMcpVersion = (name: string, version: string) =>
  api.delete(`/api/mcp/${name}/${version}`).then((r) => r.data)
export const mcpLogoUrl = (name: string) => `/api/mcp/${name}/logo`

export interface ServiceTokenCreateResponse {
  id: number
  name: string
  role: string
  token: string
  expires_at?: string | null
}

// Service tokens are only ever returned in plaintext at creation time (the
// backend stores just a hash afterward), so there is no "fetch the existing
// token" call — every connection snippet that needs a real value mints a
// fresh one.
export const createServiceToken = (name: string, role = 'admin') =>
  api
    .post<ServiceTokenCreateResponse>('/api/auth/tokens', { name, role })
    .then((r) => r.data)

export const searchMcpRegistry = (q?: string, cursor?: string) =>
  api
    .get<McpRegistrySearchResponse>('/api/mcp/registry/search', {
      params: { q, cursor },
    })
    .then((r) => r.data)
export const getMcpRegistryServer = (serverName: string) =>
  api
    .get<McpRegistryServer>(
      `/api/mcp/registry/servers/${encodeURIComponent(serverName)}`,
    )
    .then((r) => r.data)
export const importMcpFromRegistry = (body: McpRegistryImportRequest) =>
  api.post('/api/mcp/registry/import', body).then((r) => r.data)
