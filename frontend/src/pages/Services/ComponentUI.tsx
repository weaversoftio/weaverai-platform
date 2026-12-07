import { useState, useEffect } from 'react'
import { useParams } from 'react-router-dom'
import {
  getCommonBsComponentDeploymentInfo,
  getCommonBsComponentVariables,
  ensureServiceHttpRoute,
} from '../../services/api'
import { useUiLink } from '../../components/Layout/UiLinkContext'
import { getErrorMessage } from '@/utils/errors'
import '../Cluster/Page.css'
import '../Cluster/Headlamp.css'

const normalizeUiProtocol = (rawUrl: string): string => {
  if (!rawUrl) return rawUrl
  try {
    const parsed = new URL(rawUrl)
    parsed.protocol = window?.location?.protocol || parsed.protocol
    return parsed.toString()
  } catch {
    return rawUrl
  }
}

const ComponentUI = () => {
  const { componentName = '' } = useParams()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [uiUrl, setUiUrl] = useState<string | null>(null)
  const { setExternalUiUrl } = useUiLink()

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

      const info = await getCommonBsComponentDeploymentInfo(componentName)
      if (!info || !info.pods || info.pods.length === 0) {
        setError(
          'Component is not installed or no pods found. Please install the component first.',
        )
        setLoading(false)
        return
      }

      const vars = await getCommonBsComponentVariables(componentName)
      if (!vars.has_ui) {
        setError('Component does not have a UI interface.')
        setLoading(false)
        return
      }

      const data = await ensureServiceHttpRoute(componentName)
      setUiUrl(normalizeUiProtocol(data.url) || null)
    } catch (err) {
      setError(
        getErrorMessage(
          err,
          'Could not create external access. Ensure Gateway is installed.',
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

export default ComponentUI
