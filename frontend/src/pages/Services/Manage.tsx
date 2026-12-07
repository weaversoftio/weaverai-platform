import { useState, useEffect, useRef } from 'react'
import type { SyntheticEvent } from 'react'
import {
  getCommonBsComponents,
  installCommonBsComponent,
  uninstallCommonBsComponent,
  clearCommonBsInstallationState,
  getCommonBsInstallationLogs,
} from '../../services/api'
import InstallConfirmModal from '../../components/InstallConfirmModal/InstallConfirmModal'
import InstallProgress from '../../components/InstallProgress/InstallProgress'
import LogsModal from '../../components/LogsModal/LogsModal'
import { getComponentLogo } from '../../utils/componentLogos'
import { getErrorMessage } from '@/utils/errors'
import type { CatalogComponent } from '@/types/domain'
import '../Cluster/Page.css'
import './Services.css'

const ServicesManage = () => {
  const [components, setComponents] = useState<CatalogComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null) // Keep for load errors only
  const [errors, setErrors] = useState<Record<string, string | null>>({}) // Per-component errors
  const [uninstalling, setUninstalling] = useState<Record<string, boolean>>({})
  const [logs, setLogs] = useState<Record<string, string | null>>({})
  const [showModal, setShowModal] = useState(false)
  const [showProgressModal, setShowProgressModal] = useState(false)
  const [showLogsModal, setShowLogsModal] = useState(false)
  const [selectedComponent, setSelectedComponent] = useState<string | null>(
    null,
  )
  const [ongoingInstallations, setOngoingInstallations] = useState<Set<string>>(
    new Set(),
  )
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [shouldAutoRefresh, setShouldAutoRefresh] = useState(false)
  const hasCheckedOngoingRef = useRef(false)
  const refreshTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const lastUninstallTimeRef = useRef<number | null>(null)

  useEffect(() => {
    loadComponents()

    // Cleanup on unmount
    return () => {
      if (refreshTimeoutRef.current) {
        clearTimeout(refreshTimeoutRef.current)
      }
    }
  }, [])

  // Auto-refresh mechanism: poll when there are ongoing operations or recently completed uninstalls
  useEffect(() => {
    const shouldPoll = () => {
      // Poll if there are ongoing installations
      if (ongoingInstallations.size > 0) {
        return true
      }

      // Poll if there was a recent uninstall (within last 30 seconds)
      if (lastUninstallTimeRef.current) {
        const timeSinceUninstall = Date.now() - lastUninstallTimeRef.current
        if (timeSinceUninstall < 30000) {
          // 30 seconds
          return true
        }
      }

      return false
    }

    if (!shouldPoll() && !shouldAutoRefresh) {
      return
    }

    // Poll every 3 seconds when there are ongoing operations
    const intervalId = setInterval(async () => {
      if (!shouldPoll()) {
        clearInterval(intervalId)
        setIsRefreshing(false)
        setShouldAutoRefresh(false)
        return
      }

      try {
        setIsRefreshing(true)
        const data = await getCommonBsComponents()
        setComponents(data)
      } catch (err) {
        // Silently fail - don't show error for background refresh
        console.warn('Auto-refresh failed:', err)
      } finally {
        setIsRefreshing(false)
      }
    }, 3000) // Poll every 3 seconds

    return () => {
      clearInterval(intervalId)
    }
  }, [ongoingInstallations, shouldAutoRefresh])

  useEffect(() => {
    // Check for ongoing installations on initial load only
    if (hasCheckedOngoingRef.current || components.length === 0) return

    const ongoing = new Set<string>()
    for (const component of components) {
      if (
        component.installation_state === 'installing' ||
        component.installation_state === 'pending'
      ) {
        ongoing.add(component.name)
        // If there's an ongoing installation and modal is not already shown, show progress modal
        if (!showProgressModal && !selectedComponent) {
          setSelectedComponent(component.name)
          setShowProgressModal(true)
        }
      }
    }
    setOngoingInstallations(ongoing)
    hasCheckedOngoingRef.current = true
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [components]) // Only check once when components are first loaded

  const loadComponents = async (silent = false) => {
    try {
      if (!silent) {
        setLoading(true)
      }
      setError(null)
      const data = await getCommonBsComponents()
      setComponents(data)
    } catch (err) {
      if (!silent) {
        setError(getErrorMessage(err, 'Failed to load components'))
      }
    } finally {
      if (!silent) {
        setLoading(false)
      }
    }
  }

  const handleInstallClick = (componentName: string) => {
    setSelectedComponent(componentName)
    setShowModal(true)
  }

  const handleInstall = async ({
    variables,
    main_ui_route,
  }: {
    variables: Record<string, unknown>
    main_ui_route?: string
  }) => {
    if (!selectedComponent) return

    try {
      setShowModal(false)
      setShowProgressModal(true)
      // Clear component-specific error when starting new installation
      setErrors({ ...errors, [selectedComponent]: null })
      setLogs({ ...logs, [selectedComponent]: null })

      console.log(
        `Installing component: ${selectedComponent}`,
        variables,
        main_ui_route,
      )
      const result = await installCommonBsComponent(
        selectedComponent,
        variables,
        { main_ui_route },
      )
      console.log('Installation started:', result)

      // Installation is now running in background, InstallProgress will handle updates via SSE
      setOngoingInstallations((prev) => new Set([...prev, selectedComponent]))

      // Update component state locally without full refresh
      setComponents((prev) =>
        prev.map((comp) =>
          comp.name === selectedComponent
            ? {
                ...comp,
                installation_state: 'installing',
                installation_progress: 0,
              }
            : comp,
        ),
      )
    } catch (err) {
      const errorMsg = getErrorMessage(err, 'Failed to start installation')
      setErrors({ ...errors, [selectedComponent]: errorMsg })
      setShowProgressModal(false)
    }
  }

  const handleCloseProgressModal = () => {
    setShowProgressModal(false)
    setSelectedComponent(null)
    // Only refresh when user manually closes the modal
    loadComponents()
  }

  const handleInstallationComplete = async () => {
    setOngoingInstallations((prev) => {
      const newSet = new Set(prev)
      if (selectedComponent) newSet.delete(selectedComponent)
      return newSet
    })
    // Update component state locally - don't refresh yet, let user see the result
    setComponents((prev) =>
      prev.map((comp) =>
        comp.name === selectedComponent
          ? {
              ...comp,
              installation_state: 'completed',
              installation_progress: 100,
              status: 'installed',
            }
          : comp,
      ),
    )
    loadComponents()
    window.dispatchEvent(new Event('installation-complete'))
    // Don't close modal automatically - let user close it to see the result
  }

  const handleInstallationError = () => {
    setOngoingInstallations((prev) => {
      const newSet = new Set(prev)
      if (selectedComponent) newSet.delete(selectedComponent)
      return newSet
    })
    // Update component state locally - don't refresh yet, let user see the error
    setComponents((prev) =>
      prev.map((comp) =>
        comp.name === selectedComponent
          ? { ...comp, installation_state: 'failed', installation_progress: 0 }
          : comp,
      ),
    )
    // Keep modal open to show error, user can close manually
  }

  const handleCloseModal = () => {
    setShowModal(false)
    setSelectedComponent(null)
  }

  const handleUninstall = async (componentName: string) => {
    if (
      !window.confirm(`Are you sure you want to uninstall ${componentName}?`)
    ) {
      return
    }

    try {
      setUninstalling({ ...uninstalling, [componentName]: true })
      // Clear component-specific error when starting uninstallation
      setErrors({ ...errors, [componentName]: null })
      setLogs({ ...logs, [componentName]: null })

      const result = await uninstallCommonBsComponent(componentName)

      if (result.success) {
        setLogs({
          ...logs,
          [componentName]: result.logs || 'Uninstallation successful',
        })
        // Clear error on success
        setErrors({ ...errors, [componentName]: null })

        // Mark uninstall time for auto-refresh polling
        lastUninstallTimeRef.current = Date.now()
        setShouldAutoRefresh(true) // Trigger auto-refresh polling

        // Refresh immediately
        await loadComponents()

        // Clear the uninstall time after 30 seconds
        if (refreshTimeoutRef.current) {
          clearTimeout(refreshTimeoutRef.current)
        }
        refreshTimeoutRef.current = setTimeout(() => {
          lastUninstallTimeRef.current = null
          setShouldAutoRefresh(false)
        }, 30000)
      } else {
        const errorMsg = result.message || 'Uninstallation failed'
        setErrors({ ...errors, [componentName]: errorMsg })
        setLogs({ ...logs, [componentName]: result.logs || result.message })
      }
    } catch (err) {
      const errorMsg = getErrorMessage(err, 'Failed to uninstall component')
      setErrors({ ...errors, [componentName]: errorMsg })
      setLogs({
        ...logs,
        [componentName]: getErrorMessage(err, 'Uninstallation failed'),
      })
    } finally {
      setUninstalling({ ...uninstalling, [componentName]: false })
    }
  }

  const handleClearInstallationState = async (componentName: string) => {
    if (
      !window.confirm(
        `Clear installation state for ${componentName}?\n\n` +
          `This will reset the database record to uninstalled state. ` +
          `Use this if you've already manually cleaned up the cluster resources.`,
      )
    ) {
      return
    }

    try {
      setUninstalling({ ...uninstalling, [componentName]: true })
      setErrors({ ...errors, [componentName]: null })

      const result = await clearCommonBsInstallationState(componentName)

      if (result.success) {
        await loadComponents()
        setOngoingInstallations((prev) => {
          const newSet = new Set(prev)
          newSet.delete(componentName)
          return newSet
        })
      } else {
        setErrors({
          ...errors,
          [componentName]:
            result.message || 'Failed to clear installation state',
        })
      }
    } catch (err) {
      const errorMsg = getErrorMessage(
        err,
        'Failed to clear installation state',
      )
      setErrors({ ...errors, [componentName]: errorMsg })
    } finally {
      setUninstalling({ ...uninstalling, [componentName]: false })
    }
  }

  const handleStopInstallation = async (componentName: string) => {
    if (
      !window.confirm(
        `Stop installation for ${componentName} and clean up resources?\n\n` +
          `This will cancel the installation and run the uninstall pipeline to clean up any resources that were created.`,
      )
    ) {
      return
    }

    try {
      setUninstalling({ ...uninstalling, [componentName]: true })
      setErrors({ ...errors, [componentName]: null })

      // Import cancelInstallation
      const { cancelInstallation } = await import('../../services/api')
      const result = await cancelInstallation(componentName, true) // true = run uninstall

      if (result.success) {
        // Reload components to update state
        await loadComponents()
        setOngoingInstallations((prev) => {
          const newSet = new Set(prev)
          newSet.delete(componentName)
          return newSet
        })
      } else {
        setErrors({
          ...errors,
          [componentName]: result.message || 'Failed to stop installation',
        })
      }
    } catch (err) {
      const errorMsg = getErrorMessage(err, 'Failed to stop installation')
      setErrors({ ...errors, [componentName]: errorMsg })
    } finally {
      setUninstalling({ ...uninstalling, [componentName]: false })
    }
  }

  const getStatusBadge = (component: CatalogComponent) => {
    const status = component.status
    const installationState = component.installation_state

    // Show installation state if installing
    if (installationState === 'installing' || installationState === 'pending') {
      return (
        <span className="status-badge status-installing">Installing...</span>
      )
    }

    if (installationState === 'failed') {
      return (
        <span className="status-badge status-failed">Installation Failed</span>
      )
    }

    const statusClass =
      status === 'installed'
        ? 'status-installed'
        : status === 'uninstalled'
          ? 'status-uninstalled'
          : 'status-available'
    return <span className={`status-badge ${statusClass}`}>{status}</span>
  }

  if (loading) {
    return (
      <div className="page-container">
        <div className="page-header">
          <h1>Manage Services</h1>
        </div>
        <div className="page-content">
          <div>Loading components...</div>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container">
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <h1>Manage Services</h1>
          {isRefreshing && (
            <span
              style={{
                fontSize: '0.9em',
                color: 'var(--text-secondary)',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
              }}
              title="Auto-refreshing..."
            >
              <span
                style={{
                  display: 'inline-block',
                  width: '12px',
                  height: '12px',
                  border: '2px solid #ddd',
                  borderTopColor: '#007bff',
                  borderRadius: '50%',
                  animation: 'spin 0.8s linear infinite',
                }}
              />
              Refreshing...
            </span>
          )}
        </div>
        <p className="page-description">
          Manage common business services for your Kubernetes cluster. Each
          service has its own installation pipeline.
        </p>
      </div>
      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}

        {components.length === 0 ? (
          <div className="empty-state">
            <p>No components found.</p>
            <p className="empty-state-hint">
              Add components to a category directory under{' '}
              <code>backend/app/</code>.
            </p>
          </div>
        ) : (
          <div className="components-list">
            {components.map((component) => (
              <div key={component.name} className="component-card">
                {errors[component.name] && (
                  <div className="component-error">
                    {errors[component.name]}
                  </div>
                )}
                <div className="component-header">
                  <div className="component-title">
                    {(() => {
                      const logo = getComponentLogo(
                        component.name,
                        component.logo as string | null | undefined,
                        'common-bs',
                      )
                      return logo ? (
                        <img
                          src={logo}
                          alt={`${component.name} logo`}
                          className="component-logo"
                          onError={(e: SyntheticEvent<HTMLImageElement>) => {
                            e.currentTarget.style.display = 'none'
                          }}
                        />
                      ) : null
                    })()}
                    <h3>{component.name}</h3>
                    {getStatusBadge(component)}
                  </div>
                  {component.version && (
                    <span className="component-version">
                      v{component.version}
                    </span>
                  )}
                </div>

                {component.description && (
                  <p className="component-description">
                    {component.description}
                  </p>
                )}

                <div className="component-actions">
                  {component.status === 'uninstalled' ? (
                    // Show View Logs and Install buttons for uninstalled components
                    <>
                      <button
                        className="btn btn-primary"
                        onClick={() => handleInstallClick(component.name)}
                        disabled={ongoingInstallations.has(component.name)}
                        style={{ marginRight: '8px' }}
                      >
                        {ongoingInstallations.has(component.name)
                          ? 'Installing...'
                          : 'Install'}
                      </button>
                      <button
                        className="btn btn-secondary"
                        onClick={() => {
                          setSelectedComponent(component.name)
                          setShowLogsModal(true)
                        }}
                        title="View installation and uninstall logs"
                        style={{ fontSize: '0.85em', padding: '6px 12px' }}
                      >
                        View Logs
                      </button>
                    </>
                  ) : component.status === 'installed' ||
                    component.installation_state === 'failed' ||
                    component.installation_state === 'pending' ? (
                    <>
                      <button
                        className="btn btn-danger"
                        onClick={() => handleUninstall(component.name)}
                        disabled={uninstalling[component.name]}
                        title={
                          component.installation_state === 'failed' ||
                          component.installation_state === 'pending'
                            ? 'Uninstall to clean up stuck resources'
                            : 'Uninstall component'
                        }
                        style={{ marginRight: '8px' }}
                      >
                        {uninstalling[component.name]
                          ? 'Uninstalling...'
                          : 'Uninstall'}
                      </button>
                      <button
                        className="btn btn-secondary"
                        onClick={() =>
                          handleClearInstallationState(component.name)
                        }
                        disabled={uninstalling[component.name]}
                        title="Clear installation state from database (cluster already cleaned)"
                        style={{
                          fontSize: '0.85em',
                          padding: '6px 12px',
                          marginRight: '8px',
                        }}
                      >
                        Clear State
                      </button>
                      <button
                        className="btn btn-secondary"
                        onClick={() => {
                          setSelectedComponent(component.name)
                          setShowLogsModal(true)
                        }}
                        title="View installation logs"
                        style={{ fontSize: '0.85em', padding: '6px 12px' }}
                      >
                        View Logs
                      </button>
                    </>
                  ) : component.installation_state === 'installing' ? (
                    <button
                      className="btn btn-warning"
                      onClick={() => handleStopInstallation(component.name)}
                      disabled={uninstalling[component.name]}
                      title="Stop installation and clean up resources"
                    >
                      Stop Installation
                    </button>
                  ) : (
                    <button
                      className="btn btn-primary"
                      onClick={() => handleInstallClick(component.name)}
                      disabled={ongoingInstallations.has(component.name)}
                    >
                      {ongoingInstallations.has(component.name)
                        ? 'Installing...'
                        : 'Install'}
                    </button>
                  )}
                </div>

                {logs[component.name] && (
                  <div className="component-logs">
                    <strong>Logs:</strong>
                    <pre>{logs[component.name]}</pre>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
      {showModal && selectedComponent && (
        <InstallConfirmModal
          componentName={selectedComponent}
          catalog="common-bs"
          onClose={handleCloseModal}
          onConfirm={handleInstall}
        />
      )}
      {showProgressModal && selectedComponent && (
        <div className="modal-overlay install-progress-fullscreen">
          <div className="modal-content install-progress-fullscreen-content">
            <InstallProgress
              componentName={selectedComponent}
              onComplete={handleInstallationComplete}
              onError={handleInstallationError}
              onClose={handleCloseProgressModal}
            />
          </div>
        </div>
      )}
      {showLogsModal && selectedComponent && (
        <LogsModal
          componentName={selectedComponent}
          onClose={() => {
            setShowLogsModal(false)
            setSelectedComponent(null)
          }}
          getLogsFunction={getCommonBsInstallationLogs}
        />
      )}
    </div>
  )
}

export default ServicesManage
