import { useState, useEffect } from 'react'
import {
  getInferenceDeployments,
  getGpuOperatorStatus,
  installGpuOperator,
  uninstallGpuOperator,
  getGpuOperatorValues,
  updateGpuOperatorValues,
  getGpuOperatorInstallationLogs,
  getGatewayComponentStatus,
  getGatewayComponentVariables,
  getGatewayComponentDeploymentInfo,
  installGatewayComponent,
  uninstallGatewayComponent,
  getGatewayInstallationLogs,
  updateGatewayComponentValues,
} from '../../services/api'
import InstallConfirmModal from '../../components/InstallConfirmModal/InstallConfirmModal'
import { getErrorMessage } from '@/utils/errors'
import type {
  ComponentVariable,
  DeploymentInfo,
  InferenceDeployment,
} from '@/types/domain'
import '../Cluster/Page.css'
import './Inference.css'

interface PodInfo {
  name?: string
  phase?: string
  status?: string
  reason?: string
  message?: string
  ready?: string | boolean
  ready_containers?: string
  restarts?: number
  age?: string
  [key: string]: unknown
}

interface GpuOperatorStatus {
  installed?: boolean
  status?: string
  pods?: PodInfo[]
  [key: string]: unknown
}

interface GatewayStatusInfo {
  status?: string
  namespace?: string | null
  [key: string]: unknown
}

interface DeploymentRow extends InferenceDeployment {
  inference_runtime?: string
  vllm_image?: string
}

interface OperatorMessage {
  type: string
  text: string
}

const InferenceOverview = () => {
  const [deployments, setDeployments] = useState<DeploymentRow[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [gpuOperatorStatus, setGpuOperatorStatus] =
    useState<GpuOperatorStatus | null>(null)
  const [gpuOperatorValuesYaml, setGpuOperatorValuesYaml] = useState('')
  const [showOperatorValues, setShowOperatorValues] = useState(false)
  const [gpuOperatorBusyAction, setGpuOperatorBusyAction] = useState('')
  const [gpuOperatorMessage, setGpuOperatorMessage] =
    useState<OperatorMessage | null>(null)

  const [gatewayStatus, setGatewayStatus] = useState<GatewayStatusInfo | null>(
    null,
  )
  const [gatewayDeploymentInfo, setGatewayDeploymentInfo] =
    useState<DeploymentInfo | null>(null)
  const [gatewayVariables, setGatewayVariables] = useState<Record<
    string,
    unknown
  > | null>(null)
  const [gatewayValuesYaml, setGatewayValuesYaml] = useState('')
  const [showGatewayValues, setShowGatewayValues] = useState(false)
  const [gatewayLoading, setGatewayLoading] = useState(true)
  const [gatewayBusyAction, setGatewayBusyAction] = useState('')
  const [gatewayError, setGatewayError] = useState<string | null>(null)
  const [showLogsModal, setShowLogsModal] = useState(false)
  const [logsTitle, setLogsTitle] = useState('')
  const [logsContent, setLogsContent] = useState('')
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [showGatewayInstallModal, setShowGatewayInstallModal] = useState(false)

  useEffect(() => {
    loadOverviewData()
    loadGatewayState()
  }, [])

  const handleRefreshOverview = async () => {
    try {
      setRefreshing(true)
      await Promise.all([loadOverviewData(), loadGatewayState()])
    } finally {
      setRefreshing(false)
    }
  }

  const loadOverviewData = async () => {
    try {
      setLoading(true)
      setError(null)
      const [models, operatorStatus, operatorValues] = await Promise.all([
        getInferenceDeployments(),
        getGpuOperatorStatus().catch(() => null),
        getGpuOperatorValues().catch(() => ({ values_yaml: '' })),
      ])
      setDeployments(models)
      setGpuOperatorStatus(operatorStatus)
      setGpuOperatorValuesYaml(operatorValues?.values_yaml || '')
      setLoading(false)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load Serving overview'))
      setLoading(false)
    }
  }

  const loadGatewayState = async () => {
    try {
      setGatewayLoading(true)
      setGatewayError(null)
      const [status, vars] = await Promise.all([
        getGatewayComponentStatus('litellm'),
        getGatewayComponentVariables('litellm'),
      ])
      setGatewayStatus(status)
      setGatewayVariables(vars)
      setGatewayValuesYaml(vars?.values_yaml || '')
      try {
        const deployment = await getGatewayComponentDeploymentInfo(
          'litellm',
          status?.namespace || undefined,
        )
        setGatewayDeploymentInfo(deployment)
      } catch {
        setGatewayDeploymentInfo(null)
      }
    } catch (err) {
      setGatewayStatus(null)
      setGatewayDeploymentInfo(null)
      setGatewayVariables(null)
      setGatewayValuesYaml('')
      setGatewayError(
        getErrorMessage(err, 'Failed to load LiteLLM gateway state'),
      )
    } finally {
      setGatewayLoading(false)
    }
  }

  const buildDefaultGatewayVariables = (
    varsResponse: Record<string, unknown> | null,
  ) => {
    const defaults: Record<string, unknown> = {}
    const pipelineVars =
      (varsResponse?.pipeline_vars as
        Record<string, ComponentVariable | string> | undefined) || {}
    Object.entries(pipelineVars).forEach(([name, def]) => {
      if (def && typeof def === 'object' && def.default !== undefined) {
        defaults[name] = def.default
      } else if (typeof def === 'string') {
        defaults[name] = def
      }
    })
    return defaults
  }

  const handleGpuOperatorInstall = async () => {
    if (!window.confirm('Install NVIDIA GPU Operator?')) return
    try {
      setGpuOperatorBusyAction('install')
      setGpuOperatorMessage(null)
      const result = await installGpuOperator()
      setGpuOperatorMessage({
        type: 'success',
        text: result.message || 'Install started',
      })
      await loadOverviewData()
    } catch (err) {
      setGpuOperatorMessage({ type: 'error', text: getErrorMessage(err) })
    } finally {
      setGpuOperatorBusyAction('')
    }
  }

  const handleGpuOperatorUninstall = async () => {
    if (!window.confirm('Uninstall NVIDIA GPU Operator?')) return
    try {
      setGpuOperatorBusyAction('uninstall')
      setGpuOperatorMessage(null)
      const result = await uninstallGpuOperator()
      setGpuOperatorMessage({
        type: 'success',
        text: result.message || 'Uninstall started',
      })
      await loadOverviewData()
    } catch (err) {
      setGpuOperatorMessage({ type: 'error', text: getErrorMessage(err) })
    } finally {
      setGpuOperatorBusyAction('')
    }
  }

  const handleGpuOperatorReinstall = async () => {
    if (!window.confirm('Reinstall GPU Operator with current values.yaml?'))
      return
    try {
      setGpuOperatorBusyAction('reinstall')
      setGpuOperatorMessage(null)
      const result = await installGpuOperator()
      setGpuOperatorMessage({
        type: 'success',
        text: result.message || 'Reinstall started',
      })
      await loadOverviewData()
    } catch (err) {
      setGpuOperatorMessage({ type: 'error', text: getErrorMessage(err) })
    } finally {
      setGpuOperatorBusyAction('')
    }
  }

  const handleGpuOperatorSaveValues = async () => {
    try {
      setGpuOperatorBusyAction('save-values')
      setGpuOperatorMessage(null)
      const result = await updateGpuOperatorValues(gpuOperatorValuesYaml)
      setGpuOperatorMessage({
        type: 'success',
        text: result.message || 'values.yaml saved',
      })
    } catch (err) {
      setGpuOperatorMessage({ type: 'error', text: getErrorMessage(err) })
    } finally {
      setGpuOperatorBusyAction('')
    }
  }

  const handleGatewayInstall = () => {
    setGatewayError(null)
    setShowGatewayInstallModal(true)
  }

  const handleGatewayInstallConfirm = async ({
    variables,
    main_ui_route,
  }: {
    variables: Record<string, unknown>
    main_ui_route?: string
  }) => {
    try {
      setGatewayBusyAction('install')
      setGatewayError(null)
      setShowGatewayInstallModal(false)
      await installGatewayComponent('litellm', variables, { main_ui_route })
      await loadGatewayState()
      alert('LiteLLM gateway installation started. Check logs for progress.')
    } catch (err) {
      setGatewayError(getErrorMessage(err, 'Failed to install LiteLLM gateway'))
    } finally {
      setGatewayBusyAction('')
    }
  }

  const handleGatewayUninstall = async () => {
    if (!window.confirm('Uninstall LiteLLM AI Gateway?')) return
    try {
      setGatewayBusyAction('uninstall')
      setGatewayError(null)
      const varsResponse =
        gatewayVariables || (await getGatewayComponentVariables('litellm'))
      const defaults = buildDefaultGatewayVariables(varsResponse)
      await uninstallGatewayComponent('litellm', defaults)
      await loadGatewayState()
    } catch (err) {
      setGatewayError(
        getErrorMessage(err, 'Failed to uninstall LiteLLM gateway'),
      )
    } finally {
      setGatewayBusyAction('')
    }
  }

  const handleGatewayRestart = async () => {
    if (!window.confirm('Reapply current LiteLLM values with Helm upgrade?'))
      return
    try {
      setGatewayBusyAction('restart')
      setGatewayError(null)
      const varsResponse =
        gatewayVariables || (await getGatewayComponentVariables('litellm'))
      const defaults = buildDefaultGatewayVariables(varsResponse)
      await installGatewayComponent('litellm', defaults)
      await loadGatewayState()
      alert('LiteLLM Helm upgrade started.')
    } catch (err) {
      setGatewayError(getErrorMessage(err, 'Failed to reapply LiteLLM values'))
    } finally {
      setGatewayBusyAction('')
    }
  }

  const handleGatewayLogs = async () => {
    setShowLogsModal(true)
    setLogsTitle('LiteLLM Installation Logs')
    setLoadingLogs(true)
    setLogsContent('')
    try {
      const data = await getGatewayInstallationLogs('litellm')
      setLogsContent(data.logs || 'No logs available')
    } catch (err) {
      setLogsContent(`Error loading logs: ${getErrorMessage(err)}`)
    } finally {
      setLoadingLogs(false)
    }
  }

  const handleGpuOperatorLogs = async () => {
    setShowLogsModal(true)
    setLogsTitle('GPU Operator Installation Logs')
    setLoadingLogs(true)
    setLogsContent('')
    try {
      const data = await getGpuOperatorInstallationLogs()
      setLogsContent(data.logs || 'No logs available')
    } catch (err) {
      setLogsContent(`Error loading logs: ${getErrorMessage(err)}`)
    } finally {
      setLoadingLogs(false)
    }
  }

  const handleGatewaySaveValues = async () => {
    try {
      setGatewayBusyAction('save-values')
      setGatewayError(null)
      const result = await updateGatewayComponentValues(
        'litellm',
        gatewayValuesYaml,
        false,
      )
      await loadGatewayState()

      const installed =
        (gatewayStatus?.status || '').toLowerCase() === 'installed'
      if (installed) {
        const approved = window.confirm(
          'Values saved. Restart LiteLLM now to apply changes (Helm upgrade)?',
        )
        if (approved) {
          await handleGatewayRestart()
          return
        }
      }

      alert(result.message || 'Gateway values saved')
    } catch (err) {
      setGatewayError(getErrorMessage(err, 'Failed to save LiteLLM values'))
    } finally {
      setGatewayBusyAction('')
    }
  }

  // ---- Helpers ----

  const getStatusBadge = (status: string | undefined) => {
    const s = (status || 'unknown').toLowerCase()
    let cls = 'inference-status-pending'
    if (s === 'running' || s === 'installed') cls = 'inference-status-running'
    else if (s === 'degraded') cls = 'inference-status-failed'
    else if (s === 'deploying') cls = 'inference-status-deploying'
    else if (s === 'loading') cls = 'inference-status-loading'
    else if (s === 'available' || s === 'not installed')
      cls = 'inference-status-available'
    else if (s === 'failed') cls = 'inference-status-failed'
    else if (s === 'deleting') cls = 'inference-status-deleting'
    else if (s === 'pending') cls = 'inference-status-pending'
    return <span className={`inference-status-badge ${cls}`}>{status}</span>
  }

  const getStatusFromPods = (pods: Record<string, unknown>[] | undefined) => {
    if (!Array.isArray(pods) || pods.length === 0) return null

    const hasKeyword = (keywords: string[]) =>
      pods.some((pod) => {
        const raw = [pod?.phase, pod?.status, pod?.reason, pod?.message]
          .filter(Boolean)
          .join(' ')
          .toLowerCase()
        return keywords.some((keyword) => raw.includes(keyword))
      })

    const failedKeywords = [
      'failed',
      'error',
      'crash',
      'crashloopbackoff',
      'imagepullbackoff',
      'errimagepull',
      'oomkilled',
    ]
    const degradedKeywords = [
      'pending',
      'creating',
      'init',
      'initializing',
      'waiting',
      'starting',
      'startup',
    ]
    const runningKeywords = ['running', 'succeeded', 'completed', 'complete']

    if (hasKeyword(failedKeywords)) return 'failed'
    if (hasKeyword(degradedKeywords)) return 'degraded'
    if (hasKeyword(runningKeywords)) return 'running'
    return null
  }

  useEffect(() => {
    const operatorPending =
      getStatusFromPods(gpuOperatorStatus?.pods) === 'degraded'
    const gatewayPending =
      getStatusFromPods(gatewayDeploymentInfo?.pods as PodInfo[]) ===
      'degraded'
    if (
      !operatorPending &&
      !gatewayPending &&
      !gpuOperatorBusyAction &&
      !gatewayBusyAction
    ) {
      return
    }
    const interval = setInterval(() => {
      loadOverviewData()
      loadGatewayState()
    }, 3000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gpuOperatorStatus, gatewayDeploymentInfo, gpuOperatorBusyAction, gatewayBusyAction])

  // ---- Render ----

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Serving</h1>
        </div>
        <div className="page-content">
          <div>Loading Serving overview...</div>
        </div>
      </div>
    )
  }

  const operatorPods = gpuOperatorStatus?.pods || []
  const gatewayPods = (gatewayDeploymentInfo?.pods as PodInfo[]) || []
  const runningModels = deployments.filter(
    (d) => (d.status || '').toLowerCase() === 'running',
  ).length
  const operatorInstalled = Boolean(gpuOperatorStatus?.installed)
  const operatorLabel = operatorInstalled
    ? getStatusFromPods(operatorPods) ||
      (gpuOperatorStatus?.status === 'green' ? 'running' : 'degraded')
    : 'not installed'
  const gatewayLabel =
    getStatusFromPods(gatewayPods) ||
    (gatewayStatus?.status || 'available').toLowerCase()
  const gatewayInstalled =
    (gatewayStatus?.status || '').toLowerCase() === 'installed'

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <h1>Serving Overview</h1>
          <button
            className="btn btn-secondary"
            onClick={handleRefreshOverview}
            disabled={refreshing}
          >
            {refreshing ? 'Refreshing...' : 'Refresh'}
          </button>
        </div>
        <p className="page-description">
          Control installation, view logs, edit values, and inspect pod status
          for Operator and Gateway.
        </p>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}

        <div className="serving-overview-grid">
          <div className="inference-gateway-card serving-card serving-card-operator">
            <div className="inference-card-header">
              <div className="inference-card-title">
                <h3>Operator</h3>
                {getStatusBadge(operatorLabel)}
              </div>
            </div>
            <p className="inference-gateway-description">
              Install and control NVIDIA GPU Operator. Advanced
              runtime/configuration is available on the Operator page.
            </p>
            {gpuOperatorMessage && (
              <div
                className={
                  gpuOperatorMessage.type === 'error'
                    ? 'inference-error'
                    : 'gpu-operator-ok'
                }
              >
                {gpuOperatorMessage.text}
              </div>
            )}
            <div className="inference-actions">
              {!operatorInstalled ? (
                <button
                  className="btn btn-primary"
                  onClick={handleGpuOperatorInstall}
                  disabled={gpuOperatorBusyAction !== ''}
                >
                  {gpuOperatorBusyAction === 'install' && (
                    <span
                      className="inference-spinner"
                      style={{ marginRight: 6 }}
                    />
                  )}
                  {gpuOperatorBusyAction === 'install'
                    ? 'Installing...'
                    : 'Install'}
                </button>
              ) : (
                <button
                  className="btn btn-danger"
                  onClick={handleGpuOperatorUninstall}
                  disabled={gpuOperatorBusyAction !== ''}
                >
                  {gpuOperatorBusyAction === 'uninstall' && (
                    <span
                      className="inference-spinner"
                      style={{ marginRight: 6 }}
                    />
                  )}
                  {gpuOperatorBusyAction === 'uninstall'
                    ? 'Uninstalling...'
                    : 'Uninstall'}
                </button>
              )}
              <button
                className="btn btn-secondary"
                onClick={handleGpuOperatorReinstall}
                disabled={gpuOperatorBusyAction !== '' || !operatorInstalled}
              >
                {gpuOperatorBusyAction === 'reinstall' && (
                  <span
                    className="inference-spinner"
                    style={{ marginRight: 6 }}
                  />
                )}
                {gpuOperatorBusyAction === 'reinstall'
                  ? 'Reinstalling...'
                  : 'Reinstall'}
              </button>
              <button
                className="btn btn-secondary"
                onClick={handleGpuOperatorLogs}
                disabled={gpuOperatorBusyAction !== ''}
              >
                Logs
              </button>
            </div>

            <details
              className="inference-values-collapse"
              open={showOperatorValues}
              onToggle={(e) => setShowOperatorValues(e.currentTarget.open)}
            >
              <summary>values.yaml (edit)</summary>
              <div className="form-group">
                <textarea
                  className="gpu-mgmt-json-input"
                  value={gpuOperatorValuesYaml}
                  onChange={(e) => setGpuOperatorValuesYaml(e.target.value)}
                  placeholder="GPU Operator values YAML"
                  rows={12}
                />
              </div>
              <button
                className="btn btn-secondary"
                onClick={handleGpuOperatorSaveValues}
                disabled={gpuOperatorBusyAction !== ''}
              >
                {gpuOperatorBusyAction === 'save-values'
                  ? 'Saving...'
                  : 'Save values.yaml'}
              </button>
            </details>

            <div className="inference-pods">
              <h4 className="inference-pods-title">Pods and Status</h4>
              {operatorPods.length === 0 ? (
                <div className="inference-empty-pods">
                  No operator pods found.
                </div>
              ) : (
                <div className="inference-pod-list">
                  {operatorPods.map((pod) => (
                    <div key={pod.name} className="inference-pod-item">
                      <div className="inference-pod-header">
                        <span className="inference-pod-name">{pod.name}</span>
                        <span
                          className={`inference-pod-status pod-${(pod.phase || 'unknown').toLowerCase()}`}
                        >
                          {pod.phase}
                        </span>
                      </div>
                      <div className="inference-pod-details">
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Ready:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.ready_containers || '-'}
                          </span>
                        </div>
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Restarts:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.restarts ?? 0}
                          </span>
                        </div>
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Age:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.age || '-'}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="inference-gateway-card serving-card serving-card-gateway">
            <div className="inference-card-header">
              <div className="inference-card-title">
                <h3>LiteLLM</h3>
                {getStatusBadge(gatewayLoading ? 'loading' : gatewayLabel)}
              </div>
            </div>
            <p className="inference-gateway-description">
              Install and control LiteLLM as the AI Gateway.
            </p>
            {gatewayError && (
              <div className="inference-error">{gatewayError}</div>
            )}
            <div className="inference-actions">
              <button
                className={`btn ${gatewayInstalled ? 'btn-danger' : 'btn-primary'}`}
                onClick={
                  gatewayInstalled
                    ? handleGatewayUninstall
                    : handleGatewayInstall
                }
                disabled={gatewayLoading || gatewayBusyAction !== ''}
              >
                {(gatewayBusyAction === 'install' ||
                  gatewayBusyAction === 'uninstall') && (
                  <span
                    className="inference-spinner"
                    style={{ marginRight: 6 }}
                  />
                )}
                {gatewayBusyAction === 'install'
                  ? 'Installing...'
                  : gatewayBusyAction === 'uninstall'
                    ? 'Uninstalling...'
                    : gatewayInstalled
                      ? 'Uninstall'
                      : 'Install'}
              </button>
              <button
                className="btn btn-secondary"
                onClick={handleGatewayRestart}
                disabled={
                  gatewayLoading ||
                  gatewayBusyAction !== '' ||
                  !gatewayInstalled
                }
              >
                {gatewayBusyAction === 'restart'
                  ? 'Reinstalling...'
                  : 'Reinstall'}
              </button>
              <button
                className="btn btn-secondary"
                onClick={handleGatewayLogs}
                disabled={gatewayLoading}
              >
                Logs
              </button>
            </div>

            <details
              className="inference-values-collapse"
              open={showGatewayValues}
              onToggle={(e) => setShowGatewayValues(e.currentTarget.open)}
            >
              <summary>values.yaml (edit)</summary>
              <div className="form-group">
                <textarea
                  className="gpu-mgmt-json-input"
                  value={gatewayValuesYaml}
                  onChange={(e) => setGatewayValuesYaml(e.target.value)}
                  placeholder="LiteLLM values YAML"
                  rows={12}
                />
              </div>
              <button
                className="btn btn-secondary"
                onClick={handleGatewaySaveValues}
                disabled={gatewayLoading || gatewayBusyAction !== ''}
              >
                {gatewayBusyAction === 'save-values'
                  ? 'Saving...'
                  : 'Save values.yaml'}
              </button>
            </details>

            <div className="inference-pods">
              <h4 className="inference-pods-title">Pods and Status</h4>
              {gatewayPods.length === 0 ? (
                <div className="inference-empty-pods">
                  No gateway pods found.
                </div>
              ) : (
                <div className="inference-pod-list">
                  {gatewayPods.map((pod) => (
                    <div key={pod.name} className="inference-pod-item">
                      <div className="inference-pod-header">
                        <span className="inference-pod-name">{pod.name}</span>
                        <span
                          className={`inference-pod-status pod-${String(pod.phase || pod.status || 'unknown').toLowerCase()}`}
                        >
                          {pod.phase || pod.status || 'Unknown'}
                        </span>
                      </div>
                      <div className="inference-pod-details">
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Ready:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.ready_containers || pod.ready || '-'}
                          </span>
                        </div>
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Restarts:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.restarts ?? 0}
                          </span>
                        </div>
                        <div className="inference-pod-detail">
                          <span className="inference-pod-detail-label">
                            Age:
                          </span>
                          <span className="inference-pod-detail-value">
                            {pod.age || '-'}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="inference-card serving-card serving-card-models">
            <div className="inference-card-header">
              <div className="inference-card-title">
                <h3>Models</h3>
                <span className="inference-models-count">
                  {runningModels}/{deployments.length} running
                </span>
              </div>
            </div>
            {deployments.length === 0 ? (
              <div className="inference-empty-pods">No deployed models.</div>
            ) : (
              <div className="inference-models-table-wrap">
                <table className="inference-models-table">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Runtime</th>
                      <th>Status</th>
                      <th>Model</th>
                      <th>GPU</th>
                      <th>Replicas</th>
                      <th>Namespace</th>
                      <th>Image</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deployments.map((dep) => (
                      <tr key={dep.name}>
                        <td>{dep.name}</td>
                        <td className="inference-model-cell-code">
                          {dep.inference_runtime || 'vllm'}
                        </td>
                        <td>{getStatusBadge(dep.status)}</td>
                        <td className="inference-model-cell-code">
                          {dep.model_name}
                        </td>
                        <td>
                          {dep.gpu_count} x{' '}
                          {dep.gpu_resource || 'nvidia.com/gpu'}
                        </td>
                        <td>{dep.replicas}</td>
                        <td>{dep.namespace}</td>
                        <td className="inference-model-cell-code">
                          {dep.vllm_image}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>

      {showLogsModal && (
        <div className="modal-overlay">
          <div className="modal-content inference-logs-modal">
            <div className="modal-header">
              <h2>{logsTitle}</h2>
              <button
                className="modal-close"
                onClick={() => {
                  setShowLogsModal(false)
                  setLogsContent('')
                }}
              >
                &times;
              </button>
            </div>
            <div className="modal-body">
              {loadingLogs ? (
                <div className="loading-logs">Loading logs...</div>
              ) : (
                <pre className="inference-logs-content">
                  {logsContent || 'No logs available'}
                </pre>
              )}
            </div>
          </div>
        </div>
      )}

      {showGatewayInstallModal && (
        <InstallConfirmModal
          componentName="litellm"
          catalog="gateway"
          title="Install LiteLLM gateway"
          onClose={() => setShowGatewayInstallModal(false)}
          onConfirm={handleGatewayInstallConfirm}
        />
      )}
    </div>
  )
}

export default InferenceOverview
