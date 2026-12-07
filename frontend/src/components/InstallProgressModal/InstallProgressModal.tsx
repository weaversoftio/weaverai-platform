import { useEffect, useRef } from 'react'
import './InstallProgressModal.css'

interface InstallProgressModalProps {
  componentName: string
  logs?: string
  status?: string
  onClose: () => void
  serviceAccountToken?: string | null
}

const InstallProgressModal = ({
  componentName,
  logs,
  status,
  onClose,
  serviceAccountToken,
}: InstallProgressModalProps) => {
  const logsEndRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    // Auto-scroll to bottom when new logs arrive
    if (logsEndRef.current) {
      logsEndRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [logs])

  const copyToClipboard = (text: string) => {
    navigator.clipboard
      .writeText(text)
      .then(() => {
        // Could add a toast notification here
        alert('Token copied to clipboard!')
      })
      .catch((err) => {
        console.error('Failed to copy:', err)
      })
  }

  const getStatusClass = () => {
    if (status === 'success') return 'status-success'
    if (status === 'error') return 'status-error'
    return 'status-installing'
  }

  const getStatusText = () => {
    if (status === 'success') return 'Installation Successful'
    if (status === 'error') return 'Installation Failed'
    return 'Installing...'
  }

  const canClose = status === 'success' || status === 'error'

  return (
    <div className="modal-overlay">
      <div className="modal-content progress-modal">
        <div className="modal-header">
          <h2>Installing {componentName}</h2>
          {canClose && (
            <button className="modal-close" onClick={onClose}>
              ×
            </button>
          )}
        </div>
        <div className="modal-body">
          <div className={`progress-status ${getStatusClass()}`}>
            <div className="status-indicator">
              {status === 'installing' && <span className="spinner"></span>}
              {status === 'success' && <span className="status-icon">✓</span>}
              {status === 'error' && <span className="status-icon">✗</span>}
              <span className="status-text">{getStatusText()}</span>
            </div>
          </div>

          {status === 'success' && serviceAccountToken && (
            <div className="token-section">
              <div className="token-header">
                <strong>Service Account Token</strong>
                <button
                  className="btn-copy-token"
                  onClick={() => copyToClipboard(serviceAccountToken)}
                  title="Copy to clipboard"
                >
                  📋 Copy
                </button>
              </div>
              <div className="token-info">
                <p>Use this token to log in to Headlamp:</p>
                <div className="token-display">
                  <code>{serviceAccountToken}</code>
                </div>
                <div className="token-instructions">
                  <p>
                    <strong>To use this token:</strong>
                  </p>
                  <ol>
                    <li>Open Headlamp in your browser</li>
                    <li>
                      When prompted for authentication, paste the token above
                    </li>
                    <li>Click "Log In"</li>
                  </ol>
                </div>
              </div>
            </div>
          )}

          <div className="progress-logs">
            <div className="logs-header">
              <strong>Installation Logs</strong>
            </div>
            <div className="logs-content">
              {logs ? (
                <pre>{logs}</pre>
              ) : (
                <div className="logs-placeholder">Waiting for logs...</div>
              )}
              <div ref={logsEndRef} />
            </div>
          </div>

          {canClose && (
            <div className="modal-actions">
              <button className="btn btn-primary" onClick={onClose}>
                Close
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default InstallProgressModal
