import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import {
  getComponentDeploymentInfo,
  getComponentVariables,
  ensureComponentHttpRoute,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import { useUiLink } from '../../components/Layout/UiLinkContext'
import McpEntryDetail from './Mcp/McpEntryDetail'
import '../Cluster/Page.css'
import '../Cluster/Headlamp.css'

/**
 * Apps whose login flows through Keycloak (auth.*), which sends
 * frame-ancestors 'self' / X-Frame-Options: SAMEORIGIN — so they cannot be
 * framed from the platform UI host. Open in a new tab instead.
 */
const PREFER_NEW_TAB = new Set(['coworker', 'nyxus', 'gitea'])

const normalizeUiProtocol = (
  rawUrl: string | null | undefined,
): string | null | undefined => {
  if (!rawUrl) return rawUrl
  try {
    const parsed = new URL(rawUrl)
    parsed.protocol = window?.location?.protocol || parsed.protocol
    return parsed.toString()
  } catch {
    return rawUrl
  }
}

const CategoryUI = () => {
  const { category, componentName } = useParams()

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [uiUrl, setUiUrl] = useState<string | null>(null)
  const [openedExternally, setOpenedExternally] = useState(false)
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
      setOpenedExternally(false)

      const info = await getComponentDeploymentInfo(componentName!)
      if (!info || !info.pods || info.pods.length === 0) {
        setError(
          'Component is not installed or no pods found. Please install the component first.',
        )
        setLoading(false)
        return
      }

      const vars = await getComponentVariables(componentName!)
      if (!vars.has_ui) {
        setError('Component does not have a UI interface.')
        setLoading(false)
        return
      }

      const data = await ensureComponentHttpRoute(componentName!)
      const url = normalizeUiProtocol(data.url) || null
      setUiUrl(url)

      // v1 only: Keycloak-framed apps cannot run in the iframe (v2 uses AppInfoPage).
      const preferTab = PREFER_NEW_TAB.has((componentName || '').toLowerCase())
      if (preferTab && url) {
        window.open(url, '_blank', 'noopener,noreferrer')
        setOpenedExternally(true)
      }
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

  if (category === 'mcp') return <McpEntryDetail name={componentName!} />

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

  if (openedExternally) {
    return (
      <div className="headlamp-fullscreen">
        <div className="headlamp-loading" style={{ textAlign: 'center' }}>
          <p>
            <strong>{componentName}</strong> opens in a new tab — its sign-in
            page cannot run inside an embedded iframe.
          </p>
          <p>
            <a href={uiUrl} target="_blank" rel="noopener noreferrer">
              Open again
            </a>
          </p>
        </div>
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
        sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads allow-top-navigation-by-user-activation"
      />
    </div>
  )
}

export default CategoryUI
