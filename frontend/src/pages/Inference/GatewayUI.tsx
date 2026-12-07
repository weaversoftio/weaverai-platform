import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import {
  getGatewayComponentDeploymentInfo,
  getGatewayComponentVariables,
  ensureGatewayHttpRoute,
} from '../../services/api'
import { useUiLink } from '../../components/Layout/UiLinkContext'
import { getErrorMessage } from '@/utils/errors'
import '../Cluster/Page.css'
import '../Cluster/Headlamp.css'

const GatewayUI = () => {
  const { componentName = '' } = useParams<{ componentName: string }>()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [uiUrl, setUiUrl] = useState<string | null>(null)
  const { setExternalUiUrl } = useUiLink()

  const normalizeUiProtocol = (
    rawUrl: string | null | undefined,
  ): string | null | undefined => {
    if (!rawUrl) return rawUrl
    try {
      const parsed = new URL(rawUrl)
      const browserProtocol = window?.location?.protocol || parsed.protocol
      parsed.protocol = browserProtocol
      return parsed.toString()
    } catch {
      return rawUrl
    }
  }

  const resolveComponentUiUrl = (
    component: string | undefined,
    baseUrl: string | null | undefined,
  ) => {
    if (!baseUrl) return baseUrl
    const normalizedBase = String(normalizeUiProtocol(baseUrl)).replace(
      /\/+$/,
      '',
    )
    // LiteLLM serves its web UI at /ui (root is API docs).
    if (component === 'litellm') {
      // Use trailing slash to avoid LiteLLM redirecting to http://.../ui/ and causing mixed-content in iframe.
      return `${normalizedBase}/ui/`
    }
    return normalizedBase
  }

  useEffect(() => {
    if (componentName) {
      loadUi()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [componentName])

  useEffect(() => {
    setExternalUiUrl(uiUrl || null)
    return () => setExternalUiUrl(null)
  }, [uiUrl, setExternalUiUrl])

  const loadUi = async () => {
    try {
      setLoading(true)
      setError(null)
      setUiUrl(null)

      const info = await getGatewayComponentDeploymentInfo(componentName)
      if (!info || !info.pods || info.pods.length === 0) {
        setError(
          'LiteLLM is not installed or no pods found. Please install it from Serving Overview first.',
        )
        setLoading(false)
        return
      }

      const vars = await getGatewayComponentVariables(componentName)
      if (!vars.has_ui) {
        setError('LiteLLM does not expose a UI.')
        setLoading(false)
        return
      }

      const data = await ensureGatewayHttpRoute(componentName)
      setUiUrl(resolveComponentUiUrl(componentName, data.url) || null)
    } catch (err) {
      setError(
        getErrorMessage(
          err,
          'Could not expose gateway UI. Ensure Gateway-Fabric is installed.',
        ),
      )
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="headlamp-fullscreen">
        <div className="headlamp-loading">Loading {componentName}...</div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="headlamp-fullscreen">
        <div className="headlamp-error">{error}</div>
      </div>
    )
  }

  if (!uiUrl) {
    return (
      <div className="headlamp-fullscreen">
        <div className="headlamp-error">No UI URL available.</div>
      </div>
    )
  }

  return (
    <div className="headlamp-fullscreen">
      <iframe
        src={uiUrl}
        title={`${componentName} UI`}
        className="headlamp-iframe-fullscreen"
        frameBorder="0"
        allowFullScreen
        sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-modals"
      />
    </div>
  )
}

export default GatewayUI
