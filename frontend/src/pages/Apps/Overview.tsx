import { Navigate } from 'react-router-dom'
import { useAuth } from '../../auth/AuthContext'
import { useFeatures } from '../../contexts/FeaturesContext'
import AppsBundleForm from '../../components/AppsBundleForm/AppsBundleForm'
import '../Cluster/Page.css'

function AppsOverview() {
  const { appsSectionEnabled } = useFeatures()
  const { isAdmin } = useAuth()

  if (!appsSectionEnabled) {
    return <Navigate to="/cluster/overview" replace />
  }

  return (
    <div className="page-container">
      <div className="page-header">
        <h1>Apps</h1>
        <p className="page-description">
          Preview and apply release bundles to registries and catalog files.
        </p>
      </div>
      <div className="page-content">
        {isAdmin ? (
          <AppsBundleForm />
        ) : (
          <p className="page-description">
            Read-only mode: ask an admin for access.
          </p>
        )}
      </div>
    </div>
  )
}

export default AppsOverview
