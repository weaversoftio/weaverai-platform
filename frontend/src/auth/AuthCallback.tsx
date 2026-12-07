import { useState, useEffect, useRef } from 'react'
import { getUserManager } from './AuthContext'
import { postLoginPath } from '../v2/uiBase'

export default function AuthCallback() {
  const [error, setError] = useState<string | null>(null)
  // React 18 StrictMode double-invokes effects in dev; the OAuth code is
  // single-use, so a second signinRedirectCallback() redeems it again and
  // Keycloak returns 400 invalid_grant. Guard so we redeem exactly once.
  const redeemed = useRef(false)

  useEffect(() => {
    if (redeemed.current) return
    redeemed.current = true
    const mgr = getUserManager()
    if (!mgr) {
      setError('Auth system not initialized')
      return
    }
    mgr
      .signinRedirectCallback()
      .then(() => {
        window.location.replace(postLoginPath())
      })
      .catch((err) => {
        console.error('Auth callback error:', err)
        setError(err.message || 'Authentication failed')
      })
  }, [])

  if (error) {
    return (
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
          gap: '16px',
        }}
      >
        <div>Authentication failed: {error}</div>
        <button onClick={() => window.location.replace('/')}>
          Return to home
        </button>
      </div>
    )
  }

  return (
    <div
      style={{
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        height: '100vh',
      }}
    >
      <div>Completing sign-in...</div>
    </div>
  )
}
