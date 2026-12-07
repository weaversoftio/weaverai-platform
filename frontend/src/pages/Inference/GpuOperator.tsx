import { useState, useEffect, useCallback, useRef } from 'react'
import { getGpuOperatorStatus, getGpuResources } from '../../services/api'
import type { GpuResourcesResponse } from '@/types/domain'
import '../Cluster/Page.css'
import './Inference.css'

const POLL_INTERVAL = 10000

interface GpuOperatorPod {
  name: string
  phase: string
  ready_containers: string
  restarts: number
  age: string
}

interface GpuOperatorStatus {
  installed: boolean
  status?: string
  message?: string
  chart_available?: boolean
  pod_counts?: { ready: number; total: number }
  pods?: GpuOperatorPod[]
}

function formatResourceLabel(resource: string) {
  if (resource === 'nvidia.com/gpu') return 'NVIDIA GPU (full)'
  if (resource === 'amd.com/gpu') return 'AMD GPU (full)'
  const migMatch = resource.match(/nvidia\.com\/mig-(.+)/)
  if (migMatch) return `MIG ${migMatch[1]}`
  return resource
}

const InferenceGpuOperator = () => {
  const [status, setStatus] = useState<GpuOperatorStatus | null>(null)
  const [resources, setResources] = useState<GpuResourcesResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const fetchStatusAndResources = useCallback(async () => {
    try {
      const [statusData, resourcesData] = await Promise.all([
        getGpuOperatorStatus(),
        getGpuResources().catch(() => null),
      ])
      setStatus(statusData)
      setResources(resourcesData)
    } catch (err) {
      console.error('Failed to fetch GPU Operator data:', err)
      setStatus(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchStatusAndResources()
    pollRef.current = setInterval(fetchStatusAndResources, POLL_INTERVAL)
    return () => clearInterval(pollRef.current ?? undefined)
  }, [fetchStatusAndResources])

  const getStatusBadge = () => {
    if (!status) return null
    if (!status.installed)
      return (
        <span className="gpu-mgmt-badge gpu-mgmt-badge-red">Not Installed</span>
      )
    if (status.status === 'green')
      return (
        <span className="gpu-mgmt-badge gpu-mgmt-badge-green">Installed</span>
      )
    if (status.status === 'yellow')
      return (
        <span className="gpu-mgmt-badge gpu-mgmt-badge-yellow">Degraded</span>
      )
    return <span className="gpu-mgmt-badge gpu-mgmt-badge-red">Error</span>
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>GPU Operator</h1>
        </div>
        <div className="page-content">
          <div>Loading GPU Operator status...</div>
        </div>
      </div>
    )
  }

  const hasResources = resources?.available && resources.resources.length > 0

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Operator</h1>
        <p className="page-description">
          Runtime status of NVIDIA GPU Operator and available GPU resources.
        </p>
      </div>

      <div className="page-content gpu-mgmt-page">
        {/* Operator Status Card */}
        <div className="gpu-mgmt-card">
          <div className="gpu-mgmt-card-header">
            <div className="gpu-mgmt-card-title-row">
              <div className="gpu-mgmt-status-dot-wrap">
                <span
                  className={`gpu-mgmt-status-dot gpu-mgmt-dot-${
                    !status
                      ? 'grey'
                      : !status.installed
                        ? 'red'
                        : status.status === 'green'
                          ? 'green'
                          : status.status === 'yellow'
                            ? 'yellow'
                            : 'red'
                  }`}
                />
                <h3>NVIDIA GPU Operator</h3>
                {getStatusBadge()}
              </div>
            </div>
          </div>
          <div className="gpu-mgmt-card-body">
            <p className="gpu-mgmt-description">
              The NVIDIA GPU Operator automates the management of all NVIDIA
              software components needed to provision GPUs in Kubernetes,
              including drivers, container runtime, device plugin, and
              monitoring.
            </p>
            {status && (
              <div className="gpu-mgmt-info-grid">
                <div className="gpu-mgmt-info-item">
                  <span className="gpu-mgmt-info-label">Status</span>
                  <span className="gpu-mgmt-info-value">{status.message}</span>
                </div>
                {status.installed && (
                  <div className="gpu-mgmt-info-item">
                    <span className="gpu-mgmt-info-label">Namespace</span>
                    <span className="gpu-mgmt-info-value">gpu-operator</span>
                  </div>
                )}
                {status.installed && status.pod_counts && (
                  <div className="gpu-mgmt-info-item">
                    <span className="gpu-mgmt-info-label">Pods</span>
                    <span className="gpu-mgmt-info-value">
                      {status.pod_counts.ready}/{status.pod_counts.total} ready
                    </span>
                  </div>
                )}
              </div>
            )}
            {status && !status.chart_available && !status.installed && (
              <div className="gpu-mgmt-notice">
                GPU Operator is not installed. Installation and settings are
                managed from Serving Overview.
              </div>
            )}
          </div>
        </div>

        {/* GPU Resources Card */}
        <div className="gpu-mgmt-card">
          <div className="gpu-mgmt-card-header">
            <h3>GPU Resources</h3>
          </div>
          <div className="gpu-mgmt-card-body">
            {hasResources ? (
              <div className="gpu-mgmt-resources-list">
                {resources.resources.map((r) => (
                  <div key={r.resource} className="gpu-mgmt-resource-row">
                    <div className="gpu-mgmt-resource-info">
                      <span className="gpu-mgmt-resource-name">
                        {formatResourceLabel(r.resource)}
                      </span>
                      <span className="gpu-mgmt-resource-k8s">
                        {r.resource}
                      </span>
                    </div>
                    <div className="gpu-mgmt-resource-meta">
                      <span className="gpu-mgmt-resource-count">
                        {r.allocatable} allocatable
                      </span>
                      <div className="gpu-mgmt-node-chips">
                        {r.nodes.map((node) => (
                          <span key={node} className="gpu-mgmt-node-chip">
                            {node}
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="gpu-mgmt-empty-resources">
                <p>No GPU resources detected on cluster nodes.</p>
                <span className="gpu-mgmt-empty-hint">
                  {status?.installed
                    ? 'The GPU Operator is installed but no GPU hardware was detected. Ensure nodes have NVIDIA GPUs and the driver DaemonSet is running.'
                    : 'Install the GPU Operator to enable GPU resource detection.'}
                </span>
              </div>
            )}
          </div>
        </div>

        {/* Pods Card */}
        {status &&
          status.installed &&
          status.pods &&
          status.pods.length > 0 && (
            <div className="gpu-mgmt-card">
              <div className="gpu-mgmt-card-header">
                <h3>Operator Pods ({status.pods.length})</h3>
              </div>
              <div className="gpu-mgmt-card-body gpu-mgmt-card-body-table">
                <table className="gpu-mgmt-pod-table">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Status</th>
                      <th>Ready</th>
                      <th>Restarts</th>
                      <th>Age</th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.pods.map((pod) => (
                      <tr key={pod.name}>
                        <td className="gpu-mgmt-pod-name">{pod.name}</td>
                        <td>
                          <span
                            className={`gpu-mgmt-pod-status gpu-mgmt-pod-status-${pod.phase}`}
                          >
                            {pod.phase}
                          </span>
                        </td>
                        <td>{pod.ready_containers}</td>
                        <td>{pod.restarts}</td>
                        <td>{pod.age}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
      </div>
    </div>
  )
}

export default InferenceGpuOperator
