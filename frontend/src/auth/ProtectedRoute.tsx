import { useEffect, useState, type ReactNode } from 'react'
import { useAuth, getUserManager } from './AuthContext'
import LoginPage from '../pages/Auth/LoginPage'

export default function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, loading, authEnabled, handleAuth } = useAuth()
  const [loginError, setLoginError] = useState<string | null>(null)

  useEffect(() => {
    if (!loading && authEnabled && !user) {
      const mgr = getUserManager()
      if (mgr) {
        setLoginError(null)
        mgr.signinRedirect().catch((err) => {
          console.error('signinRedirect failed:', err)
          setLoginError(err.message || String(err))
        })
      }
    }
  }, [loading, authEnabled, user])

  if (loading) {
    return (
      <div
        style={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
        }}
      >
        <div>Loading...</div>
      </div>
    )
  }

  // Local (username/password) mode: no OIDC redirect — show the login form.
  if (!authEnabled && !user) {
    return <LoginPage onAuth={handleAuth} />
  }

  if (authEnabled && !user) {
    return (
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
          gap: '12px',
        }}
      >
        {loginError ? (
          <>
            <div style={{ color: 'var(--danger-fg)', fontWeight: 600 }}>
              Login redirect failed
            </div>
            <div
              style={{
                color: 'var(--text-secondary)',
                fontSize: '0.9em',
                maxWidth: '480px',
                textAlign: 'center',
              }}
            >
              {loginError}
            </div>
            <button
              onClick={() => {
                setLoginError(null)
                getUserManager()
                  ?.signinRedirect()
                  .catch((e) => setLoginError(e.message || String(e)))
              }}
              style={{ padding: '8px 20px', cursor: 'pointer' }}
            >
              Retry
            </button>
          </>
        ) : (
          <div>Redirecting to login...</div>
        )}
      </div>
    )
  }

  return <>{children}</>
}
