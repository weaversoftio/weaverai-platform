import { useState, useEffect, useRef } from 'react'
import {
  subscribeToInstallation,
  getInstallationStatus,
  cancelInstallation,
} from '../../services/api'
import type { InstallationStatus } from '@/types/domain'
import './InstallProgress.css'

interface InstallProgressProps {
  componentName: string
  onComplete?: (status: any) => void
  onError?: (status: any) => void
  onClose?: () => void
}

function InstallProgress({
  componentName,
  onComplete,
  onError,
  onClose,
}: InstallProgressProps) {
  const [status, setStatus] = useState<InstallationStatus | null>(null)
  const [logs, setLogs] = useState('')
  const [progress, setProgress] = useState(0)
  const [state, setState] = useState('installing')
  const [error, setError] = useState<string | null>(null)
  const eventSourceRef = useRef<EventSource | null>(null)
  const logsEndRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    loadInitialStatus()

    const eventSource = subscribeToInstallation(
      componentName,
      (data) => {
        handleUpdate(data)
      },
      (err) => {
        console.error('SSE error:', err)
        setError('Connection error. Please refresh the page.')
      },
    )

    eventSourceRef.current = eventSource

    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
      }
    }
  }, [componentName])

  useEffect(() => {
    if (logsEndRef.current) {
      logsEndRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [logs])

  const finishCompleted = (st: any) => {
    window.dispatchEvent(new Event('installation-complete'))
    if (onComplete) {
      onComplete(st || { state: 'completed' })
    }
  }

  const loadInitialStatus = async () => {
    try {
      const initialStatus = await getInstallationStatus(componentName)
      if (initialStatus) {
        setStatus(initialStatus)
        setState(initialStatus.state || 'installing')
        setProgress(initialStatus.progress || 0)
        setLogs(initialStatus.logs || '')

        if (initialStatus.state === 'completed') {
          finishCompleted(initialStatus)
        } else if (initialStatus.state === 'failed') {
          setError(initialStatus.error || 'Installation failed')
          if (onError) {
            onError(initialStatus)
          }
        }
      }
    } catch (err) {
      console.error('Error loading initial status:', err)
    }
  }

  const handleUpdate = async (data: any) => {
    if (data.type === 'state') {
      setState(data.state)
      if (data.state === 'completed') {
        finishCompleted(status || data.status || { state: 'completed' })
      } else if (data.state === 'failed' || data.state === 'cancelled') {
        if (onError) {
          onError(
            status || data.status || { state: data.state, error: data.error },
          )
        }
      }
    } else if (data.type === 'progress') {
      setProgress(data.progress)
    } else if (data.type === 'logs') {
      setLogs((prev) => prev + data.logs)
    } else if (data.type === 'status') {
      setStatus(data.status)
      setState(data.status.state || state)
      setProgress(data.status.progress || progress)
      setLogs(data.status.logs || logs)
      if (data.status.error && !error) {
        setError(data.status.error)
      }
    } else if (data.type === 'complete') {
      setState(data.state)
      if (data.state === 'completed') {
        finishCompleted(status || { state: 'completed' })
      } else if (data.state === 'failed') {
        setError(status?.error || 'Installation failed')
        if (onError) {
          onError(
            status || {
              state: 'failed',
              error:
                (status as InstallationStatus | null)?.error ||
                'Installation failed',
            },
          )
        }
      } else if (data.state === 'cancelled') {
        if (onError) {
          onError(
            status || { state: 'cancelled', error: 'Installation cancelled' },
          )
        }
      }
    } else if (data.type === 'error') {
      setError(data.error)
      if (onError) {
        onError({ error: data.error })
      }
    }
  }

  const handleCancel = async () => {
    const runUninstall = window.confirm(
      'Stop installation and clean up resources?\n\n' +
        'Click OK to cancel installation and run uninstall pipeline to clean up resources.\n' +
        'Click Cancel to just stop the installation without cleanup.',
    )

    try {
      await cancelInstallation(componentName, runUninstall)
      if (runUninstall) {
        setState('cancelled')
        setError(
          'Installation stopped and cleanup initiated. Check logs for details.',
        )
      } else {
        setState('cancelled')
      }
      if (onError) {
        onError({
          state: 'cancelled',
          error: runUninstall
            ? 'Installation cancelled and cleanup initiated'
            : 'Installation cancelled',
        })
      }
    } catch (err) {
      console.error('Error cancelling installation:', err)
      setError('Failed to cancel installation')
    }
  }

  const getStateColor = () => {
    switch (state) {
      case 'completed':
        return '#28a745'
      case 'failed':
      case 'cancelled':
        return '#dc3545'
      case 'installing':
        return '#007bff'
      default:
        return '#6c757d'
    }
  }

  const getStateLabel = () => {
    switch (state) {
      case 'completed':
        return 'Completed'
      case 'failed':
        return 'Failed'
      case 'cancelled':
        return 'Cancelled'
      case 'installing':
        return 'Installing'
      case 'pending':
        return 'Pending'
      default:
        return 'Unknown'
    }
  }

  return (
    <div className="install-progress">
      <div className="install-progress-header">
        <h3>Installing {componentName}</h3>
        {onClose && (
          <button type="button" className="close-button" onClick={onClose}>
            ×
          </button>
        )}
      </div>

      <div className="install-progress-body">
        <div className="progress-info">
          <div className="state-indicator" style={{ color: getStateColor() }}>
            <span className="state-label">{getStateLabel()}</span>
            {state === 'installing' && <span className="spinner">⟳</span>}
          </div>
          <div className="progress-bar-container">
            <div className="progress-bar">
              <div
                className="progress-bar-fill"
                style={{
                  width: `${progress}%`,
                  backgroundColor: getStateColor(),
                }}
              />
            </div>
            <span className="progress-text">{progress}%</span>
          </div>
        </div>

        {error && (
          <div
            className="error-message"
            style={{
              padding: '12px',
              backgroundColor: 'var(--danger-bg)',
              border: '1px solid var(--danger-border)',
              borderRadius: '4px',
              marginBottom: '16px',
              fontWeight: 'bold',
            }}
          >
            <strong>Error:</strong> {error}
          </div>
        )}

        <div className="logs-container">
          <div className="logs-header">
            <span>
              {state === 'failed'
                ? 'Installation Logs (Error Details)'
                : 'Installation Logs'}
            </span>
            {(state === 'installing' || state === 'pending') && (
              <button
                type="button"
                className="btn-cancel"
                onClick={handleCancel}
              >
                Cancel
              </button>
            )}
            {(state === 'completed' ||
              state === 'failed' ||
              state === 'cancelled') &&
              onClose && (
                <button type="button" className="btn-close" onClick={onClose}>
                  Close
                </button>
              )}
          </div>
          <div className="logs-content">
            {logs ? (
              <pre className="logs-text">{logs}</pre>
            ) : (
              <div className="logs-empty">Waiting for logs...</div>
            )}
            <div ref={logsEndRef} />
          </div>
        </div>
      </div>
    </div>
  )
}

export default InstallProgress
