import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  getInferenceDeployment,
  updateInferenceDeployment,
  createInferenceHttpRoute,
  getSuggestedExternalHostname,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type { InferenceDeployment } from '@/types/domain'
import CopyButton from '@/components/CopyButton/CopyButton'
import '../Cluster/Page.css'
import './Inference.css'

function formatArgsForDisplay(args: string): string {
  return (args || '')
    .trim()
    .replace(/\s+/g, ' ')
    .replace(/ --/g, '\n--')
}

function parseArgsFromDisplay(text: string): string {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join(' ')
}

function validateEnvVars(raw: string): string | null {
  const lines = raw
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
  for (const line of lines) {
    if (!/^[A-Za-z_][A-Za-z0-9_]*=.*/.test(line)) {
      return `Invalid env line "${line}". Use KEY=VALUE.`
    }
  }
  return null
}

const EditDeploymentPage = () => {
  const { name } = useParams<{ name: string }>()
  const navigate = useNavigate()
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [deployment, setDeployment] = useState<InferenceDeployment | null>(null)
  const [replicas, setReplicas] = useState(1)
  const [cpuRequest, setCpuRequest] = useState('2')
  const [cpuLimit, setCpuLimit] = useState('8')
  const [memoryRequest, setMemoryRequest] = useState('8Gi')
  const [memoryLimit, setMemoryLimit] = useState('16Gi')
  const [gpuCount, setGpuCount] = useState(1)
  const [extraArgsDisplay, setExtraArgsDisplay] = useState('')
  const [envVars, setEnvVars] = useState('')
  const [externalHostname, setExternalHostname] = useState('')
  const [routeBusy, setRouteBusy] = useState(false)
  const [routeMessage, setRouteMessage] = useState<string | null>(null)

  useEffect(() => {
    if (!name) return
    let cancelled = false
    ;(async () => {
      try {
        setLoading(true)
        setError(null)
        const data = await getInferenceDeployment(name)
        if (cancelled) return
        setDeployment(data)
        setReplicas(Number(data.replicas ?? 1))
        setCpuRequest(String(data.cpu_request ?? '2'))
        setCpuLimit(String(data.cpu_limit ?? '8'))
        setMemoryRequest(String(data.memory_request ?? '8Gi'))
        setMemoryLimit(String(data.memory_limit ?? '16Gi'))
        setGpuCount(Number(data.gpu_count ?? 1))
        setExtraArgsDisplay(formatArgsForDisplay(String(data.extra_args || '')))
        setEnvVars(String(data.env_vars || ''))
        try {
          const suggested = await getSuggestedExternalHostname(name)
          if (!cancelled) {
            const existing = String(data.external_endpoint || '')
            const fromUrl = existing
              .replace(/^https?:\/\//i, '')
              .split('/')[0]
              .split(':')[0]
            setExternalHostname(
              fromUrl || suggested.hostname || `${name}.inference.local`,
            )
          }
        } catch {
          if (!cancelled) {
            setExternalHostname(`${name}.inference.local`)
          }
        }
      } catch (err) {
        if (!cancelled) {
          setError(getErrorMessage(err, 'Failed to load deployment'))
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [name])

  const handleCreateOrUpdateRoute = async () => {
    if (!name) return
    setRouteBusy(true)
    setRouteMessage(null)
    setError(null)
    try {
      const result = await createInferenceHttpRoute(name, {
        hostname: externalHostname.trim() || undefined,
      })
      setRouteMessage(
        `HTTPRoute applied: ${result.hostname || externalHostname}`,
      )
      const data = await getInferenceDeployment(name)
      setDeployment(data)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to create/update HTTPRoute'))
    } finally {
      setRouteBusy(false)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name || !deployment) return
    const envError = validateEnvVars(envVars)
    if (envError) {
      setError(envError)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await updateInferenceDeployment(name, {
        replicas: Math.max(0, replicas),
        cpu_request: cpuRequest.trim() || undefined,
        cpu_limit: cpuLimit.trim() || undefined,
        memory_request: memoryRequest.trim() || undefined,
        memory_limit: memoryLimit.trim() || undefined,
        gpu_count: Math.max(0, gpuCount),
        extra_args: parseArgsFromDisplay(extraArgsDisplay),
        env_vars: envVars.trim(),
      })
      navigate('/inference/models', { state: { highlight: name } })
    } catch (err) {
      setError(getErrorMessage(err, 'Update failed'))
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-content">
          <p>Loading deployment…</p>
        </div>
      </div>
    )
  }

  if (!deployment) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-content">
          <p>{error || 'Deployment not found.'}</p>
          <Link to="/inference/models">Back to serving deployments</Link>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Edit deployment</h1>
        <p className="page-description">
          Update resources and vLLM args for <strong>{deployment.name}</strong>.
          Changes re-apply the Kubernetes Deployment and restart pods as needed.
        </p>
      </div>

      <div className="page-content components-content deploy-page-shell">
        <p className="inference-section-meta">
          <Link to="/inference/models">← Back to serving deployments</Link>
          {' · '}
          <Link to={`/inference/models/${deployment.name}/logs`}>View logs</Link>
        </p>

        <div className="deploy-modal deploy-page-modal">
          <form onSubmit={handleSubmit}>
            <div className="deploy-modal-body">
              {error && (
                <div className="inference-error-block" role="alert">
                  <div>{error}</div>
                  <CopyButton text={error} label="Copy error" />
                </div>
              )}

              <div className="form-section">
                <h3 className="form-section-title">Model</h3>
                <div className="deploy-prefill-lines">
                  <span>
                    <strong>Name</strong> {deployment.name}
                  </span>
                  <span>
                    <strong>Model</strong> {deployment.model_name}
                  </span>
                  <span>
                    <strong>Source</strong>{' '}
                    {String(deployment.model_source || 'remote')}
                  </span>
                  <span>
                    <strong>Namespace</strong>{' '}
                    {String(deployment.namespace || 'inference')}
                  </span>
                </div>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">Resources</h3>
                <div className="form-group">
                  <label htmlFor="edit-replicas">Replicas</label>
                  <input
                    id="edit-replicas"
                    type="number"
                    min={0}
                    value={replicas}
                    onChange={(e) => setReplicas(Number(e.target.value))}
                  />
                </div>
                <div className="form-row">
                  <div className="form-group">
                    <label htmlFor="edit-cpu-req">CPU request</label>
                    <input
                      id="edit-cpu-req"
                      value={cpuRequest}
                      onChange={(e) => setCpuRequest(e.target.value)}
                    />
                  </div>
                  <div className="form-group">
                    <label htmlFor="edit-cpu-lim">CPU limit</label>
                    <input
                      id="edit-cpu-lim"
                      value={cpuLimit}
                      onChange={(e) => setCpuLimit(e.target.value)}
                    />
                  </div>
                </div>
                <div className="form-row">
                  <div className="form-group">
                    <label htmlFor="edit-mem-req">Memory request</label>
                    <input
                      id="edit-mem-req"
                      value={memoryRequest}
                      onChange={(e) => setMemoryRequest(e.target.value)}
                    />
                  </div>
                  <div className="form-group">
                    <label htmlFor="edit-mem-lim">Memory limit</label>
                    <input
                      id="edit-mem-lim"
                      value={memoryLimit}
                      onChange={(e) => setMemoryLimit(e.target.value)}
                    />
                  </div>
                </div>
                <div className="form-group">
                  <label htmlFor="edit-gpu-count">GPU count</label>
                  <input
                    id="edit-gpu-count"
                    type="number"
                    min={0}
                    value={gpuCount}
                    onChange={(e) => setGpuCount(Number(e.target.value))}
                  />
                </div>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">External access</h3>
                <p className="inference-section-lead">
                  Create or update the Gateway HTTPRoute hostname for this
                  deployment. kubectl apply replaces an existing route.
                </p>
                {deployment.external_endpoint && (
                  <div className="deploy-prefill-lines" style={{ marginBottom: 12 }}>
                    <span>
                      <strong>Current</strong>{' '}
                      <CopyButton
                        text={String(deployment.external_endpoint)}
                        label="External"
                      />
                    </span>
                  </div>
                )}
                <div className="form-group">
                  <label htmlFor="edit-external-hostname">Hostname</label>
                  <input
                    id="edit-external-hostname"
                    value={externalHostname}
                    onChange={(e) => setExternalHostname(e.target.value)}
                  />
                </div>
                {routeMessage && (
                  <p className="inference-section-meta">{routeMessage}</p>
                )}
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={routeBusy || !externalHostname.trim()}
                  onClick={() => void handleCreateOrUpdateRoute()}
                >
                  {routeBusy
                    ? 'Applying…'
                    : deployment.external_endpoint
                      ? 'Update HTTPRoute'
                      : 'Create HTTPRoute'}
                </button>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">vLLM arguments</h3>
                <p className="inference-section-lead">
                  One flag per line. For models with a short context window, set{' '}
                  <code>--max-model-len</code> to match{' '}
                  <code>max_position_embeddings</code> in the model config (for
                  example <code>512</code>).
                </p>
                <div className="form-group">
                  <label htmlFor="edit-extra-args">Extra args</label>
                  <textarea
                    id="edit-extra-args"
                    rows={6}
                    value={extraArgsDisplay}
                    onChange={(e) => setExtraArgsDisplay(e.target.value)}
                    spellCheck={false}
                  />
                </div>
                <div className="form-group">
                  <label htmlFor="edit-env">Env vars (KEY=VALUE per line)</label>
                  <textarea
                    id="edit-env"
                    rows={4}
                    value={envVars}
                    onChange={(e) => setEnvVars(e.target.value)}
                    spellCheck={false}
                  />
                </div>
              </div>
            </div>

            <div className="deploy-modal-footer">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => navigate('/inference/models')}
                disabled={busy}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? 'Saving…' : 'Save and apply'}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

export default EditDeploymentPage
