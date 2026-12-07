import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { getCommonBsComponents } from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type { CatalogComponent } from '@/types/domain'
import '../Cluster/Page.css'
import './Services.css'

const ServicesOverview = () => {
  const navigate = useNavigate()
  const [components, setComponents] = useState<CatalogComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    loadComponents()
  }, [])

  const loadComponents = async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getCommonBsComponents()
      setComponents(data)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load components'))
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Services Overview</h1>
        </div>
        <div className="page-content">
          <div>Loading components...</div>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div className="page-header-title-row">
          <h1>Services Overview</h1>
        </div>
        <p className="page-description">
          Manage common business services for your Kubernetes cluster.
        </p>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}

        {components.length === 0 ? (
          <div className="empty-state">
            <p>No components found.</p>
            <p className="empty-state-hint">
              Add components to the <code>backend/app/common-bs/</code>{' '}
              directory.
            </p>
          </div>
        ) : (
          <div className="overview-nav-grid">
            {components.map((component) => (
              <button
                key={component.name}
                type="button"
                className="overview-nav-card"
                onClick={() =>
                  navigate(`/services/${component.name.toLowerCase()}/app`)
                }
              >
                <h3>{component.app_name || component.name}</h3>
                <p>{component.description || 'No description available.'}</p>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default ServicesOverview
