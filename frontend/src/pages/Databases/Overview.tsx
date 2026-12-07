import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { getDatabases } from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type { CatalogComponent } from '@/types/domain'
import '../Cluster/Page.css'
import '../Services/Services.css'

const DatabasesOverview = () => {
  const navigate = useNavigate()
  const [databases, setDatabases] = useState<CatalogComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    loadDatabases()
  }, [])

  const loadDatabases = async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getDatabases()
      setDatabases(data)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load databases'))
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Databases Overview</h1>
        </div>
        <div className="page-content">
          <div>Loading databases...</div>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div className="page-header-title-row">
          <h1>Databases Overview</h1>
        </div>
        <p className="page-description">
          Manage database components for your Kubernetes cluster.
        </p>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}

        {databases.length === 0 ? (
          <div className="empty-state">
            <p>No databases found.</p>
            <p className="empty-state-hint">
              Add databases under <code>Installation/apps/database/</code> or
              load an AppsBundle.
            </p>
          </div>
        ) : (
          <div className="overview-nav-grid">
            {databases.map((database) => (
              <button
                key={database.name}
                type="button"
                className="overview-nav-card"
                onClick={() =>
                  navigate(`/databases/${database.name.toLowerCase()}/app`)
                }
              >
                <h3>{database.app_name || database.name}</h3>
                <p>{database.description || 'No description available.'}</p>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default DatabasesOverview
