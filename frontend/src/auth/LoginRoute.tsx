import { useEffect } from 'react'
import ProtectedRoute from './ProtectedRoute'
import { postLoginPath } from '../v2/uiBase'

// Rendered only once the user is signed in: leave /login for the app. A full
// page load is needed because the router basename (/v2 or none) is fixed at
// load time.
function GoToApp() {
  useEffect(() => {
    window.location.replace(postLoginPath())
  }, [])
  return null
}

// Signed out: ProtectedRoute shows the login form (local) or redirects to
// Keycloak (SSO). Signed in: go to the app.
export default function LoginRoute() {
  return (
    <ProtectedRoute>
      <GoToApp />
    </ProtectedRoute>
  )
}
