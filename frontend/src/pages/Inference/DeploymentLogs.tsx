import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { getInferenceDeploymentLogs } from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import CopyButton from '@/components/CopyButton/CopyButton'
import '../Cluster/Page.css'
import './Inference.css'

const DeploymentLogsPage = () => {
  const { name } = useParams<{ name: string }>()
  const [logs, setLogs] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [follow, setFollow] = useState(true)
  const [tailLines, setTailLines] = useState(500)
  const [filter, setFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const preRef = useRef<HTMLPreElement | null>(null)

  useEffect(() => {
    if (!name) return undefined
    let cancelled = false
    const load = async () => {
      try {
        const data = await getInferenceDeploymentLogs(name, null, tailLines)
        if (!cancelled) {
          setLogs(data.logs || '')
          setError(null)
          setLoading(false)
        }
      } catch (err) {
        if (!cancelled) {
          setError(getErrorMessage(err, 'Failed to load logs'))
          setLoading(false)
        }
      }
    }
    load()
    if (!follow)
      return () => {
        cancelled = true
      }
    const id = setInterval(load, 2500)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [name, follow, tailLines])

  useEffect(() => {
    if (follow && preRef.current) {
      preRef.current.scrollTop = preRef.current.scrollHeight
    }
  }, [logs, follow])

  const displayed = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return logs
    return logs
      .split('\n')
      .filter((line) => line.toLowerCase().includes(q))
      .join('\n')
  }, [logs, filter])

  const download = () => {
    const blob = new Blob([logs || ''], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${name || 'deployment'}.log`
    a.click()
    URL.revokeObjectURL(url)
  }

  if (!name) {
    return (
      <div className="page-container">
        <p>
          Missing deployment name.{' '}
          <Link to="/inference/models">Back to models</Link>
        </p>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div>
          <h1>Logs: {name}</h1>
          <p className="page-description">
            <Link to="/inference/models">Back to serving deployments</Link>
          </p>
        </div>
      </div>
      <div className="page-content">
        <div className="inference-logs-toolbar">
          <label className="gpu-custom-toggle">
            <input
              type="checkbox"
              checked={follow}
              onChange={(e) => setFollow(e.target.checked)}
            />
            Follow
          </label>
          <label>
            Tail
            <select
              className="form-control"
              value={tailLines}
              onChange={(e) => setTailLines(Number(e.target.value))}
            >
              <option value={200}>200</option>
              <option value={500}>500</option>
              <option value={1000}>1000</option>
              <option value={2000}>2000</option>
            </select>
          </label>
          <input
            type="search"
            className="form-control"
            placeholder="Filter lines…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <CopyButton text={displayed || logs} label="Copy logs" />
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={download}
          >
            Download
          </button>
        </div>
        {error && (
          <div className="inference-error-block" role="alert">
            <div>{error}</div>
            <CopyButton text={error} label="Copy error" />
          </div>
        )}
        <pre ref={preRef} className="inference-logs-page-content">
          {loading ? 'Loading logs…' : displayed || 'No logs available'}
        </pre>
      </div>
    </div>
  )
}

export default DeploymentLogsPage
