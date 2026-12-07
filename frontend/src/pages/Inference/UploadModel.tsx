import { useState, useEffect, useCallback, useRef } from 'react'
import type { FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  getModelUploadCapabilities,
  presignModelUpload,
  uploadToS3,
  uploadPartsMultipart,
  completeMultipartUpload,
  startModelImport,
  getModelUploadJobs,
  getModelUploadJobLogs,
  stopModelUploadJob,
  deleteModelUploadJob,
  getInferenceModelSourceNodes,
} from '../../services/api'
import type { ModelUploadCapabilities } from '../../services/api/modelUploads'
import CopyButton from '@/components/CopyButton/CopyButton'
import { getErrorMessage } from '@/utils/errors'
import './Inference.css'

interface UploadJob {
  name: string
  status?: string
  creationTimestamp?: string
  destination_kind?: string
  destination_path?: string
  pvc_name?: string
  target_node?: string
  [key: string]: unknown
}

interface NodeSourceData {
  gpu_nodes: string[]
  all_nodes: string[]
  no_gpu_fallback: boolean
}

function formatJobCreated(ts: string | undefined) {
  if (!ts) return '—'
  try {
    const d = new Date(ts)
    if (Number.isNaN(d.getTime())) return ts
    return d.toLocaleString(undefined, {
      dateStyle: 'short',
      timeStyle: 'short',
    })
  } catch {
    return ts
  }
}

function jobStatusBadgeClass(status: string | undefined) {
  const s = (status || '').toLowerCase()
  if (s === 'active') return 'hf-job-status hf-job-status--active'
  if (s === 'succeeded') return 'hf-job-status hf-job-status--succeeded'
  if (s === 'failed') return 'hf-job-status hf-job-status--failed'
  return 'hf-job-status hf-job-status--pending'
}

function canStopJob(status: string | undefined) {
  const s = (status || '').toLowerCase()
  return s === 'active' || s === 'pending'
}

const UploadModelPage = () => {
  const navigate = useNavigate()
  const [namespace] = useState('inference')

  const [capabilities, setCapabilities] =
    useState<ModelUploadCapabilities | null>(null)

  const [modelName, setModelName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [destinationKind, setDestinationKind] = useState<'pvc' | 'hostpath'>(
    'pvc',
  )
  const [storageSize, setStorageSize] = useState('50Gi')
  const [storageClassName, setStorageClassName] = useState('')
  const [targetNode, setTargetNode] = useState('')
  const [nodeSourceData, setNodeSourceData] = useState<NodeSourceData>({
    gpu_nodes: [],
    all_nodes: [],
    no_gpu_fallback: false,
  })

  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState(0)
  const [progressLabel, setProgressLabel] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [lastDestinationPath, setLastDestinationPath] = useState<string | null>(
    null,
  )
  const [lastImport, setLastImport] = useState<{
    destination_kind: 'pvc' | 'hostpath'
    destination_path: string
    pvc_name?: string
    target_node?: string
  } | null>(null)

  const [jobs, setJobs] = useState<UploadJob[]>([])
  const [logsFor, setLogsFor] = useState<string | null>(null)
  const [logsText, setLogsText] = useState('')
  const [showLogsModal, setShowLogsModal] = useState(false)
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [openActionsFor, setOpenActionsFor] = useState<string | null>(null)
  const [stoppingJob, setStoppingJob] = useState<string | null>(null)
  const [deletingJob, setDeletingJob] = useState<string | null>(null)
  const actionsMenuRef = useRef<HTMLDivElement | null>(null)
  const logsRef = useRef<HTMLPreElement | null>(null)

  const refreshCapabilities = useCallback(async () => {
    try {
      const data = await getModelUploadCapabilities()
      setCapabilities(data)
    } catch {
      setCapabilities({ s3_ready: false, s3_reason: '', targets: [] })
    }
  }, [])

  useEffect(() => {
    refreshCapabilities()
    const id = setInterval(() => refreshCapabilities(), 15000)
    return () => clearInterval(id)
  }, [refreshCapabilities])

  useEffect(() => {
    getInferenceModelSourceNodes()
      .then((data) => {
        const gpuNodes = data?.gpu_nodes || []
        const allNodes = data?.all_nodes || []
        const fallback = !!data?.no_gpu_fallback
        const defaultNode = (fallback ? allNodes : gpuNodes)[0] || ''
        setNodeSourceData({
          gpu_nodes: gpuNodes,
          all_nodes: allNodes,
          no_gpu_fallback: fallback,
        })
        setTargetNode((prev) => prev || defaultNode)
      })
      .catch(() => {
        setNodeSourceData({
          gpu_nodes: [],
          all_nodes: [],
          no_gpu_fallback: true,
        })
      })
  }, [])

  const refreshJobs = useCallback(async () => {
    try {
      const data = await getModelUploadJobs(namespace)
      setJobs(data.jobs || [])
    } catch {
      setJobs([])
    }
  }, [namespace])

  useEffect(() => {
    refreshJobs()
    const id = setInterval(() => refreshJobs(), 12000)
    return () => clearInterval(id)
  }, [refreshJobs])

  useEffect(() => {
    const handleOutsideClick = (event: MouseEvent) => {
      if (!actionsMenuRef.current) return
      if (!actionsMenuRef.current.contains(event.target as Node)) {
        setOpenActionsFor(null)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    return () => document.removeEventListener('mousedown', handleOutsideClick)
  }, [])

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFile(e.target.files?.[0] || null)
  }

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    setMessage(null)
    setLastDestinationPath(null)
    setLastImport(null)

    if (!modelName.trim()) {
      setError('Enter a model name')
      return
    }
    if (!file) {
      setError('Choose a file to upload')
      return
    }
    if (destinationKind === 'hostpath' && !targetNode) {
      setError('Select a target node')
      return
    }

    setBusy(true)
    setProgress(0)
    try {
      setProgressLabel('Requesting upload URL…')
      const presign = await presignModelUpload({
        filename: file.name,
        size_bytes: file.size,
      })

      setProgressLabel('Uploading to object storage…')
      if (presign.mode === 'single') {
        if (!presign.url) {
          throw new Error('Server did not return an upload URL')
        }
        await uploadToS3(presign.url, file, setProgress)
      } else {
        if (!presign.parts || !presign.upload_id || !presign.part_size_bytes) {
          throw new Error('Server did not return multipart upload details')
        }
        const parts = await uploadPartsMultipart(
          presign.parts,
          file,
          presign.part_size_bytes,
          setProgress,
        )
        setProgressLabel('Finalizing upload…')
        await completeMultipartUpload({
          bucket: presign.bucket,
          object_key: presign.object_key,
          upload_id: presign.upload_id,
          parts,
        })
      }

      setProgressLabel('Importing into cluster storage…')
      const importRes = await startModelImport({
        bucket: presign.bucket,
        object_key: presign.object_key,
        name: modelName.trim(),
        namespace,
        destination_kind: destinationKind,
        storage_size:
          destinationKind === 'pvc' ? storageSize.trim() || '50Gi' : undefined,
        storage_class_name:
          destinationKind === 'pvc'
            ? storageClassName.trim() || undefined
            : undefined,
        target_node: destinationKind === 'hostpath' ? targetNode : undefined,
      })

      setMessage(
        importRes.message ||
          `Import job ${importRes.job_name} started. Destination: ${importRes.destination_path}.`,
      )
      setLastDestinationPath(importRes.destination_path)
      setLastImport({
        destination_kind: destinationKind,
        destination_path: importRes.destination_path,
        pvc_name: importRes.pvc_name,
        target_node: destinationKind === 'hostpath' ? targetNode : undefined,
      })
      setModelName('')
      setFile(null)
      refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Upload failed'))
    } finally {
      setBusy(false)
      setProgress(0)
      setProgressLabel('')
    }
  }

  const loadLogs = async (jobName: string) => {
    setLogsFor(jobName)
    setShowLogsModal(true)
    setLoadingLogs(true)
    setLogsText('')
    try {
      const data = await getModelUploadJobLogs(jobName, namespace)
      setLogsText(data.logs || '')
    } catch (e) {
      setLogsText(getErrorMessage(e, 'No logs yet'))
    } finally {
      setLoadingLogs(false)
    }
  }

  useEffect(() => {
    if (logsText && logsRef.current) {
      logsRef.current.scrollTop = logsRef.current.scrollHeight
    }
  }, [logsText])

  useEffect(() => {
    if (!showLogsModal || !logsFor) return undefined
    let cancelled = false
    const pollLogs = async () => {
      try {
        const data = await getModelUploadJobLogs(logsFor, namespace)
        if (!cancelled) {
          setLogsText(data.logs || '')
        }
      } catch (e) {
        if (!cancelled) {
          setLogsText(getErrorMessage(e, 'No logs yet'))
        }
      }
    }
    const id = setInterval(pollLogs, 2500)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [showLogsModal, logsFor, namespace])

  const handleDeployFromJob = (j: UploadJob) => {
    setOpenActionsFor(null)
    if (j.destination_kind === 'pvc' && j.pvc_name && j.destination_path) {
      navigate('/inference/models/deploy', {
        state: {
          prefill: {
            model_pvc_name: j.pvc_name,
            model_name: j.destination_path,
            repo_label: j.name,
          },
        },
      })
      return
    }
    if (j.destination_kind === 'hostpath' && j.destination_path) {
      navigate('/inference/models/deploy', {
        state: {
          prefill: {
            model_source: 'local',
            target_node: j.target_node || '',
            local_model_path: j.destination_path,
          },
        },
      })
      return
    }
    setError('Cannot deploy: missing destination info for this job.')
  }

  const handleDeleteJob = async (jobName: string) => {
    if (
      !window.confirm(
        `Delete import job "${jobName}"? This will also delete its model volume (PVC) if it created one.`,
      )
    )
      return
    setOpenActionsFor(null)
    setError(null)
    setDeletingJob(jobName)
    try {
      await deleteModelUploadJob(jobName, namespace)
      await refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Delete failed'))
    } finally {
      setDeletingJob(null)
    }
  }

  const handleStopJob = async (jobName: string) => {
    if (!window.confirm(`Stop import job "${jobName}" now?`)) return
    setOpenActionsFor(null)
    setError(null)
    setStoppingJob(jobName)
    try {
      await stopModelUploadJob(jobName, namespace)
      await refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Stop failed'))
    } finally {
      setStoppingJob(null)
    }
  }

  const s3Ready = capabilities?.s3_ready === true

  return (
    <div className="page-container overview-with-spacing hf-page">
      <div className="page-header hf-page-header">
        <h1>Upload model</h1>
        <p className="page-description hf-page-lead">
          Upload a model file to in-cluster object storage, then import into a PVC
          or legacy host path. For GPU-node gallery weights at{' '}
          <code>/srv/weaver/models</code>, use{' '}
          <a href="/inference/model-gallery">Model Gallery</a>.
        </p>
      </div>

      <div className="page-content components-content hf-page-content">
        <details className="inference-values-collapse" open>
          <summary>What to upload, and how it's laid out</summary>
          <div className="upload-help-body">
            <p>
              <strong>File type.</strong> Upload either:
            </p>
            <ul>
              <li>
                A single model file, e.g. a raw{' '}
                <code className="hf-inline-code">.gguf</code> for llama.cpp —
                it's written through as-is, no extraction needed.
              </li>
              <li>
                A <code className="hf-inline-code">.tar</code>/
                <code className="hf-inline-code">.tar.gz</code>/
                <code className="hf-inline-code">.tgz</code> archive containing
                multiple files or a whole directory tree — auto-extracted on
                import, with symlinks preserved.
              </li>
            </ul>
            <p>
              <strong>Archive layout.</strong> Whatever is inside the archive
              lands at the destination exactly as archived. To get files
              directly at the destination root, tar the <em>contents</em> of
              your model folder rather than the folder itself — e.g.{' '}
              <code className="hf-inline-code">
                tar -C /path/to/model-dir -czf model.tar.gz .
              </code>
              . If you instead run{' '}
              <code className="hf-inline-code">
                tar -czf model.tar.gz model-dir/
              </code>
              , everything ends up nested one level down, under{' '}
              <code className="hf-inline-code">model-dir/</code>.
            </p>
            <p>
              <strong>What the destination should contain, per runtime</strong>{' '}
              (matters when you deploy from it afterward):
            </p>
            <ul>
              <li>
                <strong>vLLM</strong> — a Hugging Face-format checkpoint
                directory: <code className="hf-inline-code">config.json</code>,
                tokenizer files, and{' '}
                <code className="hf-inline-code">*.safetensors</code> shards
                directly at the destination root. Point the deploy form's model
                path at the destination itself.
              </li>
              <li>
                <strong>llama.cpp</strong> — a single{' '}
                <code className="hf-inline-code">.gguf</code> file. Point the
                deploy form's model path at that exact file (uploading the raw{' '}
                <code className="hf-inline-code">.gguf</code> with no archive is
                the simplest way to get this).
              </li>
              <li>
                <strong>Whisper</strong> (speech-to-text), only via{' '}
                <em>Local path on node</em> — must be a Hugging Face cache
                layout:{' '}
                <code className="hf-inline-code">
                  models--&lt;org&gt;--&lt;repo&gt;/snapshots/&lt;sha&gt;/...
                </code>{' '}
                with weight files as relative symlinks into a sibling{' '}
                <code className="hf-inline-code">blobs/</code> directory —
                exactly what{' '}
                <code className="hf-inline-code">
                  huggingface-cli download &lt;repo-id&gt;
                </code>{' '}
                produces. Tar that cache directory up as-is; the relative
                symlinks survive extraction intact.
              </li>
            </ul>
            <p>
              <strong>Destination choice.</strong> <em>Shared volume (PVC)</em>{' '}
              is usable from any node and fits vLLM/llama.cpp.{' '}
              <em>Local path on node</em> pins the model to one node's disk and
              is what Whisper's local-model flow requires today.
            </p>
          </div>
        </details>

        {error && <div className="deploy-error hf-page-alert">{error}</div>}
        {message && (
          <div className="gpu-operator-ok hf-page-alert">
            {message}
            {lastDestinationPath && (
              <>
                {' '}
                <code className="hf-inline-code">
                  {lastDestinationPath}
                </code>{' '}
                <CopyButton text={lastDestinationPath} />
              </>
            )}
          </div>
        )}

        {lastImport?.destination_kind === 'hostpath' && (
          <div className="gpu-operator-ok hf-page-alert">
            Uploaded to node <strong>{lastImport.target_node}</strong> at{' '}
            <code className="hf-inline-code">
              {lastImport.destination_path}
            </code>
            . Continue to{' '}
            <button
              type="button"
              className="hf-deploy-next-link inference-inline-link"
              onClick={() =>
                navigate('/inference/models/deploy', {
                  state: {
                    prefill: {
                      model_source: 'local',
                      target_node: lastImport.target_node || '',
                      local_model_path: lastImport.destination_path,
                    },
                  },
                })
              }
            >
              Deploy model
            </button>{' '}
            to serve it.
          </div>
        )}

        {capabilities && !s3Ready && (
          <div className="gpu-operator-warning hf-page-alert">
            Object storage isn't ready yet, so direct-to-S3 uploads aren't
            available.
            {capabilities.s3_reason ? ` ${capabilities.s3_reason}` : ''} This
            page will pick up automatically once storage is provisioned.
          </div>
        )}

        {s3Ready && (
          <section className="hf-card hf-download-card">
            <div className="hf-card-header">
              <h2 className="hf-card-title">Upload &amp; import</h2>
              <p className="hf-card-sub">
                The file uploads directly to object storage from your browser,
                then a job imports it into the destination below.
              </p>
            </div>
            <form className="hf-download-form" onSubmit={handleUpload}>
              <div className="hf-form-grid">
                <div className="form-group">
                  <label htmlFor="um_name">Model name / slug *</label>
                  <input
                    id="um_name"
                    value={modelName}
                    onChange={(e) => setModelName(e.target.value)}
                    placeholder="e.g. my-custom-model"
                    disabled={busy}
                    required
                  />
                </div>
                <div className="form-group">
                  <label htmlFor="um_file">File *</label>
                  <input
                    id="um_file"
                    type="file"
                    onChange={handleFileChange}
                    disabled={busy}
                    required
                  />
                  <span className="form-hint">
                    Any file. <code className="hf-inline-code">.tar</code>/
                    <code className="hf-inline-code">.tar.gz</code>/
                    <code className="hf-inline-code">.tgz</code> archives are
                    auto-extracted (symlinks preserved); anything else is copied
                    through as-is.
                  </span>
                </div>
                <div className="form-group hf-form-grid--full">
                  <label>Destination *</label>
                  <div className="local-model-section" style={{ padding: 0 }}>
                    <label
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '6px',
                        marginRight: '20px',
                      }}
                    >
                      <input
                        type="radio"
                        name="destination_kind"
                        value="pvc"
                        checked={destinationKind === 'pvc'}
                        onChange={() => setDestinationKind('pvc')}
                        disabled={busy}
                      />
                      Shared volume (PVC)
                    </label>
                    <label
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '6px',
                      }}
                    >
                      <input
                        type="radio"
                        name="destination_kind"
                        value="hostpath"
                        checked={destinationKind === 'hostpath'}
                        onChange={() => setDestinationKind('hostpath')}
                        disabled={busy}
                      />
                      Local path on node (air-gapped)
                    </label>
                  </div>
                </div>

                {destinationKind === 'pvc' && (
                  <>
                    <div className="form-group">
                      <label htmlFor="um_st">PVC storage size *</label>
                      <input
                        id="um_st"
                        value={storageSize}
                        onChange={(e) => setStorageSize(e.target.value)}
                        placeholder="e.g. 50Gi"
                        disabled={busy}
                        required
                      />
                      <span className="form-hint">
                        Requested capacity for the new PVC
                      </span>
                    </div>
                    <div className="form-group">
                      <label htmlFor="um_sc">StorageClass (optional)</label>
                      <input
                        id="um_sc"
                        value={storageClassName}
                        onChange={(e) => setStorageClassName(e.target.value)}
                        placeholder="Cluster default if empty"
                        disabled={busy}
                      />
                    </div>
                  </>
                )}

                {destinationKind === 'hostpath' && (
                  <div className="form-group">
                    <label htmlFor="um_node">Target node *</label>
                    <select
                      id="um_node"
                      value={targetNode}
                      onChange={(e) => setTargetNode(e.target.value)}
                      disabled={busy}
                      required
                    >
                      <option value="">Select node</option>
                      {(nodeSourceData.no_gpu_fallback
                        ? nodeSourceData.all_nodes
                        : nodeSourceData.gpu_nodes
                      ).map((node) => (
                        <option key={node} value={node}>
                          {node}
                        </option>
                      ))}
                    </select>
                    <span className="form-hint">
                      {nodeSourceData.no_gpu_fallback
                        ? 'All cluster nodes shown (GPU fallback mode)'
                        : 'GPU-capable nodes only'}
                    </span>
                  </div>
                )}
              </div>

              {busy && (
                <div
                  className="hf-form-grid--full"
                  style={{ marginTop: '8px' }}
                >
                  <div className="upload-progress-label">
                    {progressLabel} {progress > 0 ? `${progress}%` : ''}
                  </div>
                  <div className="upload-progress-bar">
                    <div
                      className="upload-progress-bar-fill"
                      style={{ width: `${progress}%` }}
                    />
                  </div>
                </div>
              )}

              <div className="hf-card-actions">
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={busy}
                >
                  {busy ? 'Uploading…' : 'Upload & import'}
                </button>
              </div>
            </form>
          </section>
        )}

        <section className="hf-card hf-jobs-card">
          <div className="hf-card-header">
            <h2 className="hf-card-title">Import jobs</h2>
            <p className="hf-card-sub">
              Model upload import jobs (newest first).
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            style={{ marginBottom: '12px' }}
            onClick={refreshJobs}
          >
            Refresh
          </button>
          {jobs.length === 0 ? (
            <p className="hf-empty-hint">No jobs yet.</p>
          ) : (
            <div className="hf-table-wrap hf-jobs-table-wrap">
              <table className="hf-table hf-jobs-table">
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Destination</th>
                    <th>Path</th>
                    <th>Status</th>
                    <th>Created</th>
                    <th className="hf-jobs-actions-col" aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {jobs.map((j) => (
                    <tr key={j.name}>
                      <td
                        className="hf-cell-mono hf-job-name-cell"
                        title={j.name}
                      >
                        {j.name}
                      </td>
                      <td className="hf-cell-mono">
                        {j.destination_kind === 'hostpath'
                          ? `node: ${j.target_node || '—'}`
                          : j.pvc_name || '—'}
                      </td>
                      <td className="hf-cell-path" title={j.destination_path}>
                        {j.destination_path || '—'}
                      </td>
                      <td>
                        <span className={jobStatusBadgeClass(j.status)}>
                          {j.status || '—'}
                        </span>
                      </td>
                      <td className="hf-job-created-cell">
                        {formatJobCreated(j.creationTimestamp)}
                      </td>
                      <td className="hf-jobs-actions-cell">
                        <div
                          className="hf-job-actions-inline"
                          style={{
                            display: 'flex',
                            justifyContent: 'flex-end',
                            gap: '8px',
                          }}
                        >
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={
                              !canStopJob(j.status) ||
                              stoppingJob === j.name ||
                              deletingJob === j.name
                            }
                            onClick={() => handleStopJob(j.name)}
                            title={
                              canStopJob(j.status)
                                ? 'Stop this import job'
                                : 'Only Active/Pending jobs can be stopped'
                            }
                          >
                            {stoppingJob === j.name ? 'Stopping…' : 'Stop'}
                          </button>
                          <div
                            className="hf-job-actions-dropdown inference-actions-dropdown"
                            ref={
                              openActionsFor === j.name ? actionsMenuRef : null
                            }
                          >
                            <button
                              type="button"
                              className="hf-job-actions-trigger inference-settings-btn"
                              title="Actions"
                              aria-label="Job actions"
                              onClick={() =>
                                setOpenActionsFor((prev) =>
                                  prev === j.name ? null : j.name,
                                )
                              }
                            >
                              <span
                                className="inference-settings-icon"
                                aria-hidden
                              >
                                ⚙
                              </span>
                            </button>
                            {openActionsFor === j.name && (
                              <div className="inference-actions-menu hf-job-actions-menu">
                                <button
                                  type="button"
                                  className="inference-actions-menu-item"
                                  onClick={() => {
                                    loadLogs(j.name)
                                    setOpenActionsFor(null)
                                  }}
                                >
                                  Logs
                                </button>
                                <button
                                  type="button"
                                  className="inference-actions-menu-item"
                                  onClick={() => handleDeployFromJob(j)}
                                  disabled={!j.destination_path}
                                >
                                  Deploy
                                </button>
                                <button
                                  type="button"
                                  className="inference-actions-menu-item danger"
                                  disabled={
                                    deletingJob === j.name ||
                                    stoppingJob === j.name
                                  }
                                  onClick={() => handleDeleteJob(j.name)}
                                >
                                  {deletingJob === j.name
                                    ? 'Deleting…'
                                    : 'Delete'}
                                </button>
                              </div>
                            )}
                          </div>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
      {showLogsModal && logsFor && (
        <div className="modal-overlay">
          <div className="modal-content inference-logs-modal">
            <div className="modal-header">
              <h2>Logs: {logsFor}</h2>
              <button
                className="modal-close"
                onClick={() => {
                  setShowLogsModal(false)
                  setLogsFor(null)
                  setLogsText('')
                }}
              >
                &times;
              </button>
            </div>
            <div className="modal-body">
              {loadingLogs ? (
                <div className="loading-logs">Loading logs...</div>
              ) : (
                <pre ref={logsRef} className="inference-logs-content">
                  {logsText || 'No logs available'}
                </pre>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default UploadModelPage
