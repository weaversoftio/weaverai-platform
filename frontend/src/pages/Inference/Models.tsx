import { useState, useEffect, useRef } from 'react'
import { useNavigate, Link, useLocation } from 'react-router-dom'
import {
  getInferenceDeployments,
  getInferenceDeploymentStatus,
  restartInferenceDeployment,
  stopInferenceDeployment,
  deleteInferenceDeployment,
  updateInferenceDeployment,
  createInferenceHttpRoute,
  addInferenceModelToGateway,
  getGpuOperatorStatus,
  getSuggestedExternalHostname,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type { InferenceDeployment } from '@/types/domain'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import CopyButton from '@/components/CopyButton/CopyButton'
import ModelImportsPanel from './ModelImportsPanel'
import GatewayModelsPanel from './GatewayModelsPanel'
import '../Cluster/Page.css'
import './Inference.css'

interface DeploymentRow extends InferenceDeployment {
  inference_runtime?: string
  gpu_pinning_enabled?: boolean
  gpu_device_index?: number | null
  gpu_device_uuid?: string | null
  extra_args?: string | null
  external_access_error?: string | null
}

function formatVramMib(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—'
  if (value >= 1024) return `${(value / 1024).toFixed(1)} GiB`
  return `${Math.round(value)} MiB`
}

function formatStatusLabel(status: string | undefined): string {
  const s = (status || 'unknown').toLowerCase()
  if (s === 'starting') return 'Starting (loading)'
  return status || 'unknown'
}

const InferenceModels = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const confirm = useConfirm()
  const [deployments, setDeployments] = useState<DeploymentRow[]>([])
  const [liveStatus, setLiveStatus] = useState<Record<string, any>>({})
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [routeBanner, setRouteBanner] = useState<string | null>(null)
  const [actionBanner, setActionBanner] = useState<{
    kind: 'success' | 'error'
    text: string
  } | null>(null)
  const [highlightName, setHighlightName] = useState<string | null>(null)
  const [editingScale, setEditingScale] = useState<Record<string, number>>({})
  const [scalingInProgress, setScalingInProgress] = useState<
    Record<string, boolean>
  >({})
  const [restarting, setRestarting] = useState<Record<string, boolean>>({})
  const [stopping, setStopping] = useState<Record<string, boolean>>({})
  const [starting, setStarting] = useState<Record<string, boolean>>({})
  const [deleting, setDeleting] = useState<Record<string, boolean>>({})
  const [creatingRoute, setCreatingRoute] = useState<Record<string, boolean>>(
    {},
  )
  const [addingToGateway, setAddingToGateway] = useState<
    Record<string, boolean>
  >({})
  const [openActionsFor, setOpenActionsFor] = useState<string | null>(null)
  const [gpuOperatorStatus, setGpuOperatorStatus] = useState<any>(null)
  const [routeModal, setRouteModal] = useState<{
    name: string
    hostname: string
  } | null>(null)
  const [routeModalBusy, setRouteModalBusy] = useState(false)

  const actionsMenuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const state = location.state as {
      externalAccessError?: string | null
      highlight?: string | null
    } | null
    if (!state) return
    if (state.externalAccessError) {
      setRouteBanner(state.externalAccessError)
    }
    if (state.highlight) {
      setHighlightName(state.highlight)
    }
    if (state.externalAccessError || state.highlight) {
      navigate(location.pathname, { replace: true, state: {} })
    }
  }, [location.state, location.pathname, navigate])

  useEffect(() => {
    if (!highlightName || loading) return
    const escaped =
      typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
        ? CSS.escape(highlightName)
        : highlightName.replace(/"/g, '\\"')
    const row = document.querySelector(`[data-deployment-name="${escaped}"]`)
    if (!(row instanceof HTMLElement)) {
      setHighlightName(null)
      return
    }
    if (typeof row.scrollIntoView === 'function') {
      row.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }
    const timer = window.setTimeout(() => setHighlightName(null), 3000)
    return () => window.clearTimeout(timer)
  }, [highlightName, loading, deployments])

  useEffect(() => {
    loadDeployments()
    getGpuOperatorStatus()
      .then(setGpuOperatorStatus)
      .catch(() => setGpuOperatorStatus(null))
    const interval = setInterval(() => {
      refreshDeploymentList()
    }, 15000)
    return () => clearInterval(interval)
  }, [])

  const loadDeployments = async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getInferenceDeployments()
      setDeployments(data)
      setLoading(false)
      refreshStatuses(data)
    } catch (err) {
      setError(
        getErrorMessage(err, 'Failed to load deployments'),
      )
      setLoading(false)
    }
  }

  // Background poll: re-fetch the deployment list itself (so newly created
  // or deleted deployments show up without a manual reload), then refresh
  // live status for whatever the list now contains. No loading spinner.
  const refreshDeploymentList = async () => {
    try {
      const data = await getInferenceDeployments()
      setDeployments(data)
      refreshStatuses(data)
    } catch {
      // Transient poll failure — keep showing the last good list.
    }
  }

  const refreshStatuses = async (
    depList: InferenceDeployment[] | null = null,
  ) => {
    const deps = depList || deployments
    if (deps.length === 0) return
    setRefreshing(true)
    try {
      const results = await Promise.all(
        deps.map(async (d) => {
          try {
            const status = await getInferenceDeploymentStatus(d.name)
            return { name: d.name, status }
          } catch {
            return { name: d.name, status: null }
          }
        }),
      )
      setLiveStatus((prev) => {
        const next: Record<string, any> = { ...prev }
        results.forEach(({ name, status }) => {
          if (status) next[name] = status
        })
        return next
      })
    } finally {
      setRefreshing(false)
    }
  }

  const handleRestart = async (name: string) => {
    if (
      !(await confirm({
        title: 'Restart deployment',
        message: `Restart inference deployment "${name}"?`,
        confirmLabel: 'Restart',
      }))
    )
      return
    try {
      setRestarting((p) => ({ ...p, [name]: true }))
      await restartInferenceDeployment(name)
      await refreshStatuses()
      setActionBanner({ kind: 'success', text: `Restarted ${name}` })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to restart: ${getErrorMessage(err, 'Restart failed')}`,
      })
    } finally {
      setRestarting((p) => ({ ...p, [name]: false }))
    }
  }

  const handleStop = async (name: string) => {
    if (
      !(await confirm({
        title: 'Stop deployment',
        message: `Stop inference deployment "${name}" by scaling to 0 replicas?`,
        confirmLabel: 'Stop',
        danger: true,
      }))
    )
      return
    try {
      setStopping((p) => ({ ...p, [name]: true }))
      await stopInferenceDeployment(name)
      const data = await getInferenceDeployments()
      setDeployments(data)
      await refreshStatuses(data)
      setActionBanner({ kind: 'success', text: `Stopped ${name}` })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to stop: ${getErrorMessage(err, 'Stop failed')}`,
      })
    } finally {
      setStopping((p) => ({ ...p, [name]: false }))
    }
  }

  const handleStart = async (name: string, replicas: number = 1) => {
    const targetReplicas = Math.max(1, Number(replicas) || 1)
    if (
      !(await confirm({
        title: 'Start deployment',
        message: `Start inference deployment "${name}" with ${targetReplicas} replica${targetReplicas === 1 ? '' : 's'}?`,
        confirmLabel: 'Start',
      }))
    )
      return
    try {
      setStarting((p) => ({ ...p, [name]: true }))
      await updateInferenceDeployment(name, { replicas: targetReplicas })
      const data = await getInferenceDeployments()
      setDeployments(data)
      await refreshStatuses(data)
      setActionBanner({ kind: 'success', text: `Started ${name}` })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to start: ${getErrorMessage(err, 'Start failed')}`,
      })
    } finally {
      setStarting((p) => ({ ...p, [name]: false }))
    }
  }

  const handleDelete = async (dep: InferenceDeployment) => {
    const name = dep?.name
    const id = dep?.id
    if (!name) return
    if (
      !(await confirm({
        title: 'Delete deployment',
        message: `Delete inference deployment "${name}"? Staged gallery files are kept.`,
        confirmLabel: 'Delete',
        danger: true,
      }))
    )
      return
    try {
      setDeleting((p) => ({ ...p, [name]: true }))
      await deleteInferenceDeployment(name, id)
      setDeployments((prev) => prev.filter((d) => d.name !== name))
      setLiveStatus((prev) => {
        const next = { ...prev }
        delete next[name]
        return next
      })
      setActionBanner({
        kind: 'success',
        text: `Deployment deleted successfully: ${name}`,
      })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to delete: ${getErrorMessage(err, 'Delete failed')}`,
      })
    } finally {
      setDeleting((p) => ({ ...p, [name]: false }))
    }
  }

  const handleViewLogs = (name: string) => {
    navigate(`/inference/models/${encodeURIComponent(name)}/logs`)
  }

  const handleScale = async (name: string, newReplicas: number) => {
    if (scalingInProgress[name]) return
    try {
      setScalingInProgress((p) => ({ ...p, [name]: true }))
      setActionBanner({
        kind: 'success',
        text: `Scaling ${name} to ${newReplicas} replica${newReplicas === 1 ? '' : 's'}…`,
      })
      await updateInferenceDeployment(name, { replicas: newReplicas })
      const data = await getInferenceDeployments()
      setDeployments(data)
      await refreshStatuses(data)
      setEditingScale((p) => {
        const next = { ...p }
        delete next[name]
        return next
      })
      setActionBanner({
        kind: 'success',
        text: `${name} is now ${newReplicas} replica${newReplicas === 1 ? '' : 's'}`,
      })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to scale: ${getErrorMessage(err, 'Scale failed')}`,
      })
    } finally {
      setScalingInProgress((p) => ({ ...p, [name]: false }))
    }
  }

  const handleCreateHttpRoute = async (name: string) => {
    try {
      const suggested = await getSuggestedExternalHostname(name)
      setRouteModal({
        name,
        hostname: suggested.hostname || `${name}.inference.local`,
      })
    } catch {
      setRouteModal({ name, hostname: `${name}.inference.local` })
    }
  }

  const submitCreateHttpRoute = async () => {
    if (!routeModal) return
    try {
      setRouteModalBusy(true)
      setCreatingRoute((p) => ({ ...p, [routeModal.name]: true }))
      const result = await createInferenceHttpRoute(routeModal.name, {
        hostname: routeModal.hostname.trim() || undefined,
      })
      if (result.success) {
        const data = await getInferenceDeployments()
        setDeployments(data)
        setRouteModal(null)
        setActionBanner({
          kind: 'success',
          text: `External access created: ${result.hostname}`,
        })
      }
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to create external route: ${getErrorMessage(err, 'HTTPRoute failed')}`,
      })
    } finally {
      setRouteModalBusy(false)
      if (routeModal) {
        setCreatingRoute((p) => ({ ...p, [routeModal.name]: false }))
      }
    }
  }

  const handleAddToGateway = async (name: string) => {
    try {
      setAddingToGateway((p) => ({ ...p, [name]: true }))
      const result = await addInferenceModelToGateway(name)
      setActionBanner({
        kind: 'success',
        text: result.message || `Model "${name}" added to gateway`,
      })
    } catch (err) {
      setActionBanner({
        kind: 'error',
        text: `Failed to add model to gateway: ${getErrorMessage(err)}`,
      })
    } finally {
      setAddingToGateway((p) => ({ ...p, [name]: false }))
    }
  }

  useEffect(() => {
    const handleOutsideClick = (event: MouseEvent) => {
      if (!actionsMenuRef.current) return
      if (!actionsMenuRef.current.contains(event.target as Node)) {
        setOpenActionsFor(null)
      }
    }
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || !openActionsFor) return
      const trigger = document.getElementById(
        `inference-actions-${openActionsFor}`,
      )
      setOpenActionsFor(null)
      trigger?.focus()
    }

    document.addEventListener('mousedown', handleOutsideClick)
    document.addEventListener('keydown', handleEscape)
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [openActionsFor])

  const getStatusBadge = (status: string | undefined) => {
    const s = (status || 'unknown').toLowerCase()
    let cls = 'inference-status-pending'
    if (s === 'running') cls = 'inference-status-running'
    else if (s === 'starting' || s === 'deploying')
      cls = 'inference-status-deploying'
    else if (s === 'failed') cls = 'inference-status-failed'
    else if (s === 'stopped') cls = 'inference-status-stopped'
    else if (s === 'deleting') cls = 'inference-status-deleting'
    return (
      <span className={`inference-status-badge ${cls}`}>
        {formatStatusLabel(status)}
      </span>
    )
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Models</h1>
        </div>
        <div className="page-content">
          <ModelImportsPanel />
          <div>Loading deployments...</div>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
          <h1>Models</h1>
          {refreshing && (
            <span className="inference-refreshing">
              <span className="inference-spinner"></span>
              Refreshing...
            </span>
          )}
        </div>
        <p className="page-description">
          Models currently serving on the cluster. Stage weights on the{' '}
          <Link to="/inference/model-gallery">Model Gallery</Link>, or download
          from <Link to="/inference/huggingface">HuggingFace</Link> for remote
          deploy.
        </p>
        {gpuOperatorStatus && !gpuOperatorStatus.installed && (
          <div className="gpu-operator-warning">
            NVIDIA GPU Operator is not installed. Serving deployments requiring
            GPU will not be scheduled.
          </div>
        )}
      </div>

      <div className="page-content components-content inference-models-page">
        {error && (
          <div className="error-message" role="alert">
            {error}
          </div>
        )}
        {actionBanner && (
          <div
            className={`inference-upload-message inference-upload-message-${actionBanner.kind === 'success' ? 'success' : 'error'}`}
            role={actionBanner.kind === 'error' ? 'alert' : 'status'}
          >
            {actionBanner.text}
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginLeft: 12 }}
              onClick={() => setActionBanner(null)}
            >
              Dismiss
            </button>
          </div>
        )}
        {routeBanner && (
          <div className="error-message" role="alert">
            <strong>External access:</strong> {routeBanner}
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginLeft: 12 }}
              onClick={() => setRouteBanner(null)}
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="inference-deploy-card">
          <div>
            <h3>Stage a model</h3>
            <p>
              Upload and deploy model weights from a GPU node&apos;s local
              gallery.
            </p>
          </div>
          <button
            className="btn btn-primary inference-deploy-btn"
            onClick={() => navigate('/inference/model-gallery')}
          >
            Model Gallery
          </button>
        </div>

        <ModelImportsPanel />

        <GatewayModelsPanel />

        <section className="inference-serving-section">
          <h2 className="inference-section-title">Serving deployments</h2>
          <p className="inference-section-lead">
            Live vLLM / llama.cpp / whisper workloads on the cluster. Includes
            platform deploys and Deployments labeled for Serving Monitoring (
            <code>weaverai.io/type=inference</code>).
          </p>
        </section>

        {deployments.length === 0 ? (
          error ? null : (
            <div className="inference-empty">
              <h2>No serving deployments</h2>
              <p>
                Deploy from the Model Gallery, or label an existing Deployment with{' '}
                <code>weaverai.io/type=inference</code> (plus a matching Service) to
                list it here.
              </p>
            </div>
          )
        ) : (
          <div className="inference-models-table-wrap">
            <table className="inference-models-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Runtime</th>
                  <th>Status</th>
                  <th>Model</th>
                  <th>Replicas</th>
                  <th>GPU</th>
                  <th>Pods</th>
                  <th>Endpoint</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {deployments.map((dep) => {
                  const live = liveStatus[dep.name]
                  const pods = live?.pods || []
                  // Prefer live status once polled. Until then, do not trust the
                  // list "running" fallback (Deployment readyReplicas can lie /
                  // disagree with container Ready) — show starting when replicas > 0.
                  const listStatus = (dep.status || 'unknown').toLowerCase()
                  let displayStatus: string
                  if (live?.display_status) {
                    displayStatus = live.display_status
                  } else if (
                    listStatus === 'running' &&
                    Number(dep.replicas ?? 0) > 0
                  ) {
                    displayStatus = 'starting'
                  } else {
                    displayStatus = dep.status || 'unknown'
                  }
                  const readyContainers =
                    live?.pod_ready_containers ??
                    pods.reduce((acc: number, p: { ready?: string }) => {
                      const [a] = String(p.ready || '0/0').split('/')
                      return acc + (parseInt(a, 10) || 0)
                    }, 0)
                  const totalContainers =
                    live?.pod_total_containers ??
                    pods.reduce((acc: number, p: { ready?: string }) => {
                      const parts = String(p.ready || '0/0').split('/')
                      return acc + (parseInt(parts[1] || '0', 10) || 0)
                    }, 0)
                  const notReadyReason = live?.not_ready_reason
                  const replicasValue = live?.desired_replicas ?? dep.replicas
                  const readyPods =
                    live?.ready_replicas ?? live?.current_replicas ?? null
                  const desiredPods = live?.desired_replicas ?? replicasValue
                  const podsSummary = live
                    ? `${readyPods ?? 0} / ${desiredPods ?? 0} pods ready`
                    : 'checking…'
                  const containersSummary =
                    live &&
                    (live.pod_ready_containers != null ||
                      live.pod_total_containers != null)
                      ? `Containers: ${live.pod_ready_containers ?? readyContainers} / ${live.pod_total_containers ?? totalContainers}`
                      : null
                  const isStopped =
                    String(displayStatus).toLowerCase() === 'stopped'
                  const isScaledToZero =
                    isStopped || Number(replicasValue) === 0
                  const managed = dep.platform_managed !== false

                  const pinned =
                    live?.gpu_pinning_enabled ?? dep.gpu_pinning_enabled
                  const pinIndex =
                    live?.gpu_device_index ?? dep.gpu_device_index
                  const pinUuid =
                    live?.gpu_device_uuid ?? dep.gpu_device_uuid
                  const usedMib = live?.gpu_memory_used_mib
                  const totalMib = live?.gpu_memory_total_mib
                  const gpuCount = Number(
                    live?.gpu_count ?? dep.gpu_count ?? 0,
                  )
                  const gpuResource =
                    live?.gpu_resource || dep.gpu_resource || 'nvidia.com/gpu'
                  const reservedUtil =
                    live?.gpu_reserved_util ??
                    (() => {
                      const args = String(dep.extra_args || '')
                      const m = args.match(
                        /--gpu-memory-utilization\s+([0-9.]+)/i,
                      )
                      return m ? parseFloat(m[1]) : null
                    })()
                  const hasVramSample =
                    usedMib != null && totalMib != null && totalMib > 0
                  const usesGpu =
                    Boolean(pinned && pinIndex != null) ||
                    gpuCount > 0 ||
                    hasVramSample ||
                    (reservedUtil != null &&
                      !Number.isNaN(reservedUtil) &&
                      reservedUtil > 0)
                  let gpuPrimary: string
                  if (pinned && pinIndex != null) {
                    gpuPrimary = `GPU ${pinIndex}`
                  } else if (usesGpu) {
                    gpuPrimary = `${gpuCount > 0 ? gpuCount : 1}× ${gpuResource}`
                  } else {
                    gpuPrimary = 'CPU'
                  }

                  return (
                    <tr
                      key={`${dep.namespace || 'inference'}/${dep.name}`}
                      data-deployment-name={dep.name}
                      className={
                        highlightName === dep.name
                          ? 'inference-row-highlight'
                          : undefined
                      }
                    >
                      <td>
                        <div className="inference-row-title">{dep.name}</div>
                        <div className="inference-row-subtitle">
                          {dep.namespace}
                          {!managed && ' · cluster (labeled)'}
                        </div>
                        {dep.error_message && (
                          <div className="inference-row-error">
                            {dep.error_message}
                          </div>
                        )}
                      </td>
                      <td>{dep.inference_runtime || 'vllm'}</td>
                      <td>
                        {getStatusBadge(displayStatus)}
                        {notReadyReason &&
                          String(displayStatus).toLowerCase() ===
                            'starting' && (
                            <div className="inference-row-subtitle">
                              {notReadyReason}
                            </div>
                          )}
                      </td>
                      <td>
                        <div className="inference-model-cell-code">
                          {dep.model_name}
                        </div>
                      </td>
                      <td>
                        {managed && editingScale[dep.name] !== undefined ? (
                          <div className="inference-scale-editor">
                            <input
                              type="number"
                              min="0"
                              max="16"
                              aria-label={`Replicas for ${dep.name}`}
                              value={editingScale[dep.name]}
                              disabled={scalingInProgress[dep.name]}
                              onChange={(e) =>
                                setEditingScale((p) => ({
                                  ...p,
                                  [dep.name]: parseInt(e.target.value, 10) || 0,
                                }))
                              }
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') {
                                  e.preventDefault()
                                  handleScale(dep.name, editingScale[dep.name])
                                }
                                if (e.key === 'Escape') {
                                  e.preventDefault()
                                  setEditingScale((p) => {
                                    const next = { ...p }
                                    delete next[dep.name]
                                    return next
                                  })
                                }
                              }}
                            />
                            <button
                              type="button"
                              className="btn btn-primary"
                              disabled={scalingInProgress[dep.name]}
                              onClick={() =>
                                handleScale(dep.name, editingScale[dep.name])
                              }
                            >
                              {scalingInProgress[dep.name]
                                ? 'Scaling…'
                                : 'Save'}
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary"
                              disabled={scalingInProgress[dep.name]}
                              onClick={() =>
                                setEditingScale((p) => {
                                  const next = { ...p }
                                  delete next[dep.name]
                                  return next
                                })
                              }
                            >
                              Cancel
                            </button>
                          </div>
                        ) : managed ? (
                          <button
                            className="inference-replicas-link"
                            title="Click to scale"
                            onClick={() =>
                              setEditingScale((p) => ({
                                ...p,
                                [dep.name]: replicasValue,
                              }))
                            }
                          >
                            {replicasValue}
                          </button>
                        ) : (
                          <span title="Scale only for platform-managed deploys">
                            {replicasValue}
                          </span>
                        )}
                      </td>
                      <td>
                        <div title={pinUuid || undefined}>
                          {pinned && pinIndex != null
                            ? `GPU ${pinIndex}`
                            : gpuPrimary}
                        </div>
                        {hasVramSample && (
                          <div className="inference-row-subtitle">
                            VRAM {formatVramMib(usedMib)} /{' '}
                            {formatVramMib(totalMib)}
                          </div>
                        )}
                        {reservedUtil != null &&
                          !Number.isNaN(reservedUtil) && (
                            <div className="inference-row-subtitle">
                              vLLM reservation {Math.round(reservedUtil * 100)}%
                            </div>
                          )}
                      </td>
                      <td>
                        <div>{podsSummary}</div>
                        {containersSummary && (
                          <div className="inference-row-subtitle">
                            {containersSummary}
                          </div>
                        )}
                        {pods[0] && (
                          <div className="inference-row-subtitle">
                            {pods[0].status}
                            {notReadyReason ? ` · ${notReadyReason}` : ''}
                          </div>
                        )}
                      </td>
                      <td>
                        {dep.api_endpoint ? (
                          <CopyButton
                            text={dep.api_endpoint}
                            label="Internal"
                          />
                        ) : (
                          '-'
                        )}
                        {dep.external_endpoint && (
                          <CopyButton
                            text={dep.external_endpoint}
                            label="External"
                          />
                        )}
                      </td>
                      <td>
                        <div
                          className="inference-actions-dropdown"
                          ref={
                            openActionsFor === dep.name ? actionsMenuRef : null
                          }
                        >
                          <button
                            id={`inference-actions-${dep.name}`}
                            type="button"
                            className="inference-settings-btn"
                            aria-haspopup="menu"
                            aria-expanded={openActionsFor === dep.name}
                            onClick={() =>
                              setOpenActionsFor((prev) =>
                                prev === dep.name ? null : dep.name,
                              )
                            }
                          >
                            <span className="inference-settings-icon">⚙</span>
                            Actions
                          </button>

                          {openActionsFor === dep.name && (
                            <div
                              className="inference-actions-menu"
                              role="menu"
                              aria-labelledby={`inference-actions-${dep.name}`}
                            >
                              {managed && (
                                <button
                                  type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                  onClick={() => {
                                    navigate(
                                      `/inference/models/${dep.name}/edit`,
                                    )
                                    setOpenActionsFor(null)
                                  }}
                                >
                                  Edit
                                </button>
                              )}
                              <button
                                type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                onClick={() => {
                                  handleViewLogs(dep.name)
                                  setOpenActionsFor(null)
                                }}
                              >
                                View Logs
                              </button>
                              {managed && (
                                <button
                                  type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                  onClick={() => {
                                    handleAddToGateway(dep.name)
                                    setOpenActionsFor(null)
                                  }}
                                  disabled={addingToGateway[dep.name]}
                                >
                                  {addingToGateway[dep.name]
                                    ? 'Adding to LiteLLM...'
                                    : 'Add to LiteLLM'}
                                </button>
                              )}
                              <button
                                type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                onClick={() => {
                                  handleRestart(dep.name)
                                  setOpenActionsFor(null)
                                }}
                                disabled={restarting[dep.name]}
                              >
                                {restarting[dep.name]
                                  ? 'Restarting...'
                                  : 'Restart'}
                              </button>
                              {managed &&
                                (isScaledToZero ? (
                                  <button
                                    type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                    onClick={() => {
                                      handleStart(dep.name, replicasValue)
                                      setOpenActionsFor(null)
                                    }}
                                    disabled={starting[dep.name]}
                                  >
                                    {starting[dep.name]
                                      ? 'Starting...'
                                      : 'Start'}
                                  </button>
                                ) : (
                                  <button
                                    type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                    onClick={() => {
                                      handleStop(dep.name)
                                      setOpenActionsFor(null)
                                    }}
                                    disabled={stopping[dep.name]}
                                  >
                                    {stopping[dep.name]
                                      ? 'Stopping...'
                                      : 'Stop (scale to 0)'}
                                  </button>
                                ))}
                              {managed && !dep.external_endpoint && (
                                <button
                                  type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item"
                                  onClick={() => {
                                    handleCreateHttpRoute(dep.name)
                                    setOpenActionsFor(null)
                                  }}
                                  disabled={creatingRoute[dep.name]}
                                >
                                  {creatingRoute[dep.name]
                                    ? 'Creating External Access...'
                                    : 'Create External Access'}
                                </button>
                              )}
                              {managed && (
                                <button
                                  type="button"
                                  role="menuitem"
                                  className="inference-actions-menu-item danger"
                                  onClick={() => {
                                    handleDelete(dep)
                                    setOpenActionsFor(null)
                                  }}
                                  disabled={deleting[dep.name]}
                                >
                                  {deleting[dep.name]
                                    ? 'Deleting...'
                                    : 'Delete'}
                                </button>
                              )}
                              {!managed && (
                                <div className="inference-row-subtitle" style={{ padding: '8px 12px' }}>
                                  Labeled cluster workload — Edit / Delete /
                                  Scale via kubectl or redeploy in WAIP.
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}

        {routeModal && (
          <div className="modal-overlay" role="dialog" aria-modal="true">
            <div className="deploy-modal" style={{ maxWidth: 480 }}>
              <div className="deploy-modal-body">
                <h3>Create External Access</h3>
                <p className="inference-section-lead">
                  Create a Gateway HTTPRoute for{' '}
                  <strong>{routeModal.name}</strong>. Override the hostname if
                  needed.
                </p>
                <div className="form-group">
                  <label htmlFor="route-hostname">Hostname</label>
                  <input
                    id="route-hostname"
                    value={routeModal.hostname}
                    onChange={(e) =>
                      setRouteModal({
                        ...routeModal,
                        hostname: e.target.value,
                      })
                    }
                    autoFocus
                  />
                </div>
              </div>
              <div className="deploy-modal-footer">
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={routeModalBusy}
                  onClick={() => setRouteModal(null)}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={routeModalBusy || !routeModal.hostname.trim()}
                  onClick={() => void submitCreateHttpRoute()}
                >
                  {routeModalBusy ? 'Creating…' : 'Create'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

export default InferenceModels
