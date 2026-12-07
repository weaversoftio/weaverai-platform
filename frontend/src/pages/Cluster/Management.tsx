import { useState, useEffect } from 'react'
import { getCurrentCluster } from '../../services/api'
import type { Cluster } from '@/types/domain'
import './Page.css'
import './Management.css'

interface ClusterManagementProps {
  embedded?: boolean
}

function ClusterManagement({ embedded = false }: ClusterManagementProps) {
  const [cluster, setCluster] = useState<Cluster | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    loadCluster()
  }, [])

  const loadCluster = async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getCurrentCluster()
      setCluster(data)
    } catch (err) {
      if ((err as any)?.response?.status === 404) {
        setCluster(null)
      } else {
        setError(
          (err as any)?.response?.data?.detail || 'Failed to load cluster',
        )
      }
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    if (embedded) {
      return <div>Loading cluster information...</div>
    }

    return (
      <div className="page-container">
        <div className="page-header">
          <h1>Cluster Management</h1>
        </div>
        <div className="page-content">
          <div>Loading cluster information...</div>
        </div>
      </div>
    )
  }

  if (!cluster) {
    if (embedded) {
      return (
        <div className="no-cluster-message">
          <p>No cluster configured.</p>
          <p>Please configure a cluster to manage it.</p>
        </div>
      )
    }

    return (
      <div className="page-container">
        <div className="page-header">
          <h1>Cluster Management</h1>
        </div>
        <div className="page-content">
          <div className="no-cluster-message">
            <p>No cluster configured.</p>
            <p>Please configure a cluster to manage it.</p>
          </div>
        </div>
      </div>
    )
  }

  const content = (
    <>
      {error && <div className="error-message">{error}</div>}

      <div className="cluster-info-card">
        <div className="cluster-info-header">
          <h2>Cluster Information</h2>
          <span
            className={`cluster-status ${cluster.is_connected ? 'connected' : 'disconnected'}`}
          >
            {cluster.is_connected ? 'Connected' : 'Disconnected'}
          </span>
        </div>

        <div className="cluster-info-details">
          <div className="info-row">
            <label>Name:</label>
            <span>{cluster.name}</span>
          </div>
          <div className="info-row">
            <label>API URL:</label>
            <span className="api-url">{cluster.api_url}</span>
          </div>
          <div className="info-row">
            <label>Created:</label>
            <span>{new Date(cluster.created_at ?? '').toLocaleString()}</span>
          </div>
        </div>
      </div>
    </>
  )

  if (embedded) {
    return <div className="management-content">{content}</div>
  }

  return (
    <div className="page-container">
      <div className="page-header">
        <h1>Cluster Management</h1>
      </div>
      <div className="page-content management-content">{content}</div>
    </div>
  )
}

export default ClusterManagement
