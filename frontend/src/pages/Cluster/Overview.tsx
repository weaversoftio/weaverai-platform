import { useCallback, useEffect, useState } from 'react'
import { getClusterOverviewSnapshot } from '../../services/api'
import './Page.css'
import './Overview.css'

const INFRA_GROUPS = [
  { title: 'Gateway', componentName: 'Gateway-Fabric' },
  { title: 'Storage', componentName: 'mayastor' },
  { title: 'Load Balancer', componentName: 'MetalLB' },
]

interface PodCounts {
  total: number
  running: number
  pending: number
  failed: number
  succeeded: number
}

interface OverviewMetrics {
  node_count: number
  namespace_count: number
  pod_counts: PodCounts
}

interface NodeResource {
  name?: string
  cpu?: { capacity?: number; allocatable?: number }
  memory?: { capacity?: number; allocatable?: number }
  [key: string]: unknown
}

interface InfraComponent {
  name?: string
  status?: string
  installed?: boolean
  message?: string
  [key: string]: unknown
}

interface NormalizedOverview {
  metrics: OverviewMetrics
  node_resources: NodeResource[]
  infrastructure_components: InfraComponent[]
}

const normalizeOverview = (raw: any): NormalizedOverview => {
  const metricsRaw = raw?.metrics || {}
  const podCountsRaw = metricsRaw.pod_counts || {}

  return {
    metrics: {
      node_count: Number(metricsRaw.node_count) || 0,
      namespace_count: Number(metricsRaw.namespace_count) || 0,
      pod_counts: {
        total: Number(podCountsRaw.total) || 0,
        running: Number(podCountsRaw.running) || 0,
        pending: Number(podCountsRaw.pending) || 0,
        failed: Number(podCountsRaw.failed) || 0,
        succeeded: Number(podCountsRaw.succeeded) || 0,
      },
    },
    node_resources: Array.isArray(raw?.node_resources)
      ? raw.node_resources
      : [],
    infrastructure_components: Array.isArray(raw?.infrastructure_components)
      ? raw.infrastructure_components
      : [],
  }
}

function ClusterOverview() {
  const [overview, setOverview] = useState<NormalizedOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  const fetchOverview = useCallback(async (isRefresh = false) => {
    try {
      if (isRefresh) {
        setRefreshing(true)
      } else {
        setLoading(true)
        setError(null)
      }
      const data = await getClusterOverviewSnapshot()
      setOverview(normalizeOverview(data))
    } catch (err) {
      if ((err as any)?.response?.status === 404) {
        setError('No cluster connected')
      } else {
        setError(
          (err as any)?.response?.data?.detail ||
            'Failed to load cluster overview',
        )
      }
    } finally {
      if (isRefresh) {
        setRefreshing(false)
      } else {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    fetchOverview(false)
  }, [fetchOverview])

  const formatBytes = (bytes: unknown) => {
    const value = Number(bytes)
    if (!Number.isFinite(value) || value <= 0) return '0 B'
    const k = 1024
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
    const i = Math.floor(Math.log(value) / Math.log(k))
    return Math.round((value / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i]
  }

  const formatCPU = (cores: unknown) => {
    const value = Number(cores)
    if (!Number.isFinite(value) || value <= 0) return '0m'
    if (value < 1) {
      return Math.round(value * 1000) + 'm'
    }
    return Math.round(value * 100) / 100 + ' cores'
  }

  const getStatusLabel = (status: string | undefined, installed: boolean) => {
    if (!installed) return 'Not Installed'
    if (status === 'green') return 'Healthy'
    if (status === 'yellow') return 'Warning'
    if (status === 'red') return 'Degraded'
    return 'Unknown'
  }

  if (loading) {
    return (
      <div className="page-container">
        <div className="page-header">
          <h1>Cluster Overview</h1>
        </div>
        <div className="page-content">
          <div className="loading-message">Loading cluster overview...</div>
        </div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="page-container">
        <div className="page-header">
          <h1>Cluster Overview</h1>
        </div>
        <div className="page-content">
          <div className="error-message">{error}</div>
        </div>
      </div>
    )
  }

  const metrics = overview?.metrics || {
    node_count: 0,
    pod_counts: { total: 0, running: 0, pending: 0, failed: 0, succeeded: 0 },
    namespace_count: 0,
  }
  const podCounts = metrics.pod_counts || {
    total: 0,
    running: 0,
    pending: 0,
    failed: 0,
    succeeded: 0,
  }
  const nodeResources = Array.isArray(overview?.node_resources)
    ? overview.node_resources
    : []
  const infrastructureComponents = Array.isArray(
    overview?.infrastructure_components,
  )
    ? overview.infrastructure_components
    : []

  const infraByName = new Map(
    infrastructureComponents.map((item) => [item.name, item]),
  )

  return (
    <div className="page-container">
      <div className="page-header">
        <h1>Cluster Overview</h1>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => fetchOverview(true)}
          disabled={refreshing}
        >
          {refreshing ? 'Refreshing...' : 'Refresh'}
        </button>
      </div>
      <div className="page-content overview-content">
        <div className="overview-grid">
          <div className="overview-card metric-card">
            <h2>Nodes</h2>
            <div className="metric-value">{metrics.node_count}</div>
          </div>
          <div className="overview-card metric-card">
            <h2>Pods</h2>
            <div className="metric-value">{podCounts.total}</div>
            <div className="pod-breakdown">
              <span>Running: {podCounts.running}</span>
              <span>Pending: {podCounts.pending}</span>
              <span>Succeeded: {podCounts.succeeded}</span>
              <span>Failed: {podCounts.failed}</span>
            </div>
          </div>
        </div>

        <div className="overview-card resource-card">
          <h2>Resource Usage of All Nodes</h2>
          <div className="resource-table-wrap">
            <table className="resource-table">
              <thead>
                <tr>
                  <th>Node</th>
                  <th>CPU Capacity</th>
                  <th>CPU Allocatable</th>
                  <th>Memory Capacity</th>
                  <th>Memory Allocatable</th>
                </tr>
              </thead>
              <tbody>
                {nodeResources.length === 0 && (
                  <tr>
                    <td colSpan={5} className="empty-cell">
                      No node resource data available.
                    </td>
                  </tr>
                )}
                {nodeResources.map((node) => (
                  <tr key={node.name || 'unknown-node'}>
                    <td>{node.name || '-'}</td>
                    <td>{formatCPU(node?.cpu?.capacity)}</td>
                    <td>{formatCPU(node?.cpu?.allocatable)}</td>
                    <td>{formatBytes(node?.memory?.capacity)}</td>
                    <td>{formatBytes(node?.memory?.allocatable)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="overview-card infrastructure-card">
          <h2>Infrastructure Components</h2>
          <div className="infra-grid">
            {INFRA_GROUPS.map((group) => {
              const component = infraByName.get(group.componentName)
              const statusLabel = getStatusLabel(
                component?.status,
                Boolean(component?.installed),
              )
              return (
                <div key={group.title} className="infra-item">
                  <div className="infra-title">{group.title}</div>
                  <div className="infra-component-name">
                    {group.componentName}
                  </div>
                  <div
                    className={`infra-status status-${component?.status || 'unknown'}`}
                  >
                    {statusLabel}
                  </div>
                  <div className="infra-message">
                    {component?.message || 'No status reported yet.'}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}

export default ClusterOverview
