import { api, API_BASE_URL, getAccessToken } from './client'
import type { InstallationStatus, InstallationUpdate } from '@/types/domain'

export const getInstallationStatus = async (
  componentName: string,
): Promise<InstallationStatus> => {
  const { data } = await api.get(`/api/installations/${componentName}/status`)
  return data
}

export const cancelInstallation = async (
  componentName: string,
  runUninstall = false,
) => {
  const { data } = await api.post(
    `/api/installations/${componentName}/cancel`,
    null,
    { params: { run_uninstall: runUninstall } },
  )
  return data
}

/** SSE stream of real-time installation updates. Returns the EventSource so the caller can close it. */
export const subscribeToInstallation = (
  componentName: string,
  onUpdate: (update: InstallationUpdate) => void,
  onError: ((error: unknown) => void) | null = null,
): EventSource => {
  const token = getAccessToken()
  const url = token
    ? `${API_BASE_URL}/api/installations/${componentName}/stream?access_token=${encodeURIComponent(token)}`
    : `${API_BASE_URL}/api/installations/${componentName}/stream`

  const eventSource = new EventSource(url)

  eventSource.onmessage = (event) => {
    try {
      const data: InstallationUpdate = JSON.parse(event.data)
      onUpdate(data)

      // Close connection when installation is complete.
      if (data.type === 'complete') {
        eventSource.close()
      }
    } catch (error) {
      console.error('Error parsing SSE message:', error)
      onError?.(error)
    }
  }

  eventSource.onerror = (error) => {
    console.error('SSE connection error:', error)
    onError?.(error)
    eventSource.close()
  }

  return eventSource
}
