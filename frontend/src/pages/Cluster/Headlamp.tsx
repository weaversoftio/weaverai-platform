import { useState, useEffect } from 'react'
import { getHeadlampUrl } from '../../services/api'
import { useUiLink } from '../../components/Layout/UiLinkContext'
import './Page.css'
import './Headlamp.css'

function Headlamp() {
  const [headlampUrl, setHeadlampUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { setExternalUiUrl } = useUiLink()

  useEffect(() => {
    loadHeadlampUrl()
  }, [])

  useEffect(() => {
    setExternalUiUrl(headlampUrl || null)
    return () => setExternalUiUrl(null)
  }, [headlampUrl, setExternalUiUrl])

  const loadHeadlampUrl = async () => {
    try {
      setLoading(true)
      setError(null)

      const data = await getHeadlampUrl()
      console.log('Headlamp URL from API:', data.url)

      // Use the URL directly - browser will resolve DNS
      setHeadlampUrl(data.url)
    } catch (err) {
      console.error('Error loading Headlamp URL:', err)
      setError(
        (err as any)?.response?.data?.detail ||
          (err as any)?.message ||
          'Failed to load Headlamp URL',
      )
    } finally {
      setLoading(false)
    }
  }

  const handleIframeLoad = () => {
    console.log('Iframe loaded')
  }

  const handleIframeError = () => {
    console.error('Iframe failed to load')
    setError(
      'Failed to load Headlamp. This might be due to CORS or X-Frame-Options restrictions.',
    )
  }

  if (loading) {
    return (
      <div className="headlamp-fullscreen">
        <div className="headlamp-loading">Loading Headlamp...</div>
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

  return (
    <div className="headlamp-fullscreen">
      {headlampUrl && (
        <iframe
          src={headlampUrl}
          title="Headlamp Dashboard"
          className="headlamp-iframe-fullscreen"
          frameBorder="0"
          allowFullScreen
          onLoad={handleIframeLoad}
          onError={handleIframeError}
        />
      )}
    </div>
  )
}

export default Headlamp
