/**
 * Barrel for the WeaverAI API client.
 *
 * Replaces the former monolithic `services/api.js`; every symbol that file
 * exported is re-exported here, so `import { ... } from '@/services/api'`
 * (or relative `../services/api`) keeps working unchanged.
 */
import { api } from './client'

export {
  api,
  setGetAccessToken,
  setOnAuthExpired,
  API_BASE_URL,
} from './client'

export * from './clusters'
export * from './appsBundle'
export * from './registry'
export * from './catalog'
export * from './components'
export * from './commonBs'
export * from './gateway'
export * from './databases'
export * from './installations'
export * from './inference'
export * from './gatewayModels'
export * from './huggingface'
export * from './modelUploads'
export * from './management'
export * from './gpuOperator'
export * from './backups'
export * from './dumps'
export * from './configBackups'
export * from './skills'
export * from './assistant'
export * from './n8n'
export * from './clusterMonitoring'
export * from './appHistory'
export * from './feedback'
export * from './storage'
export * from './sbom'
export * from './securityPosture'

export const getReleaseNotes = async () => {
  const { data } = await api.get('/api/release-notes')
  return data
}
