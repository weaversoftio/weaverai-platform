import { useState, useEffect, useRef } from 'react'
import { getErrorMessage } from '@/utils/errors'
import './LogsModal.css'

interface LogsResult {
  logs?: string
  error?: string | null
  [key: string]: unknown
}

interface LogsModalProps {
  componentName: string
  onClose: () => void
  getLogsFunction: (componentName: string) => Promise<LogsResult>
}

const LogsModal = ({
  componentName,
  onClose,
  getLogsFunction,
}: LogsModalProps) => {
  const [logs, setLogs] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const logsEndRef = useRef<HTMLPreElement | null>(null)

  useEffect(() => {
    loadLogs()
  }, [componentName])

  useEffect(() => {
    // Auto-scroll to bottom when logs are loaded
    if (logsEndRef.current) {
      logsEndRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [logs])

  const loadLogs = async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getLogsFunction(componentName)
      setLogs(data.logs || '')
      if (data.error) {
        setError(data.error)
      }
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load logs'))
      setLogs('')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-content logs-modal">
        <div className="modal-header">
          <h2>Installation Logs: {componentName}</h2>
          <button className="modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-body logs-modal-body">
          {loading ? (
            <div className="loading-logs">Loading logs...</div>
          ) : error ? (
            <div className="error-message">
              <strong>Error:</strong> {error}
            </div>
          ) : (
            <>
              {logs ? (
                <pre ref={logsEndRef} className="logs-content">
                  {logs}
                </pre>
              ) : (
                <div className="logs-empty">No logs available</div>
              )}
            </>
          )}
        </div>
        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={loadLogs}
            disabled={loading}
          >
            Refresh
          </button>
        </div>
      </div>
    </div>
  )
}

export default LogsModal
