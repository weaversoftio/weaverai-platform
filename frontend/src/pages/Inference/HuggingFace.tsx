import { useState, useEffect, useCallback, useRef } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  startHuggingFaceDownload,
  getHuggingFaceJobs,
  getHuggingFaceJobLogs,
  stopHuggingFaceJob,
  deleteHuggingFaceJob,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import './Inference.css'

interface HfJob {
  name: string
  repo_id?: string
  pvc_name?: string
  storage_request?: string
  capacity?: string
  status?: string
  creationTimestamp?: string
  [key: string]: unknown
}

const PVC_PREFIX = 'weaverai-hf-'

function mountPathFromJob(j: HfJob) {
  const pvc = j.pvc_name
  if (!pvc || typeof pvc !== 'string') return ''
  const slug = pvc.startsWith(PVC_PREFIX) ? pvc.slice(PVC_PREFIX.length) : ''
  return slug ? `/models/hf/${slug}` : ''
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

function formatSize(j: HfJob) {
  const req = j.storage_request
  const cap = j.capacity
  if (req && cap && req !== cap) return `${req} / ${cap}`
  return cap || req || '—'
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

const HuggingFacePage = () => {
  const navigate = useNavigate()
  const [repoId, setRepoId] = useState('')
  const [revision, setRevision] = useState('')
  const [hfToken, setHfToken] = useState('')
  const [namespace] = useState('inference')
  const [storageSize, setStorageSize] = useState('50Gi')
  const [storageClassName, setStorageClassName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [jobs, setJobs] = useState<HfJob[]>([])
  const [logsFor, setLogsFor] = useState<string | null>(null)
  const [logsText, setLogsText] = useState('')
  const [showLogsModal, setShowLogsModal] = useState(false)
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [openActionsFor, setOpenActionsFor] = useState<string | null>(null)
  const [stoppingJob, setStoppingJob] = useState<string | null>(null)
  const [deletingJob, setDeletingJob] = useState<string | null>(null)
  const actionsMenuRef = useRef<HTMLDivElement | null>(null)
  const logsRef = useRef<HTMLPreElement | null>(null)

  const refreshJobs = useCallback(async () => {
    try {
      const data = await getHuggingFaceJobs(namespace)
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

  const handleDownload = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    setMessage(null)
    if (!repoId.trim()) {
      setError('Enter a HuggingFace repo id')
      return
    }
    setBusy(true)
    try {
      const res = await startHuggingFaceDownload({
        repo_id: repoId.trim(),
        revision: revision.trim() || undefined,
        namespace,
        hf_token: hfToken.trim() || undefined,
        storage_size: (storageSize || '50Gi').trim(),
        storage_class_name: storageClassName.trim() || undefined,
      })
      const pvcInfo = res.pvc_name ? ` PVC: ${res.pvc_name}.` : ''
      setMessage(
        (res.message || `Job ${res.job_name} started.`) +
          ` Local dir: ${res.local_dir}.${pvcInfo}`,
      )
      setRepoId('')
      refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Download failed'))
    } finally {
      setBusy(false)
    }
  }

  const loadLogs = async (jobName: string) => {
    setLogsFor(jobName)
    setShowLogsModal(true)
    setLoadingLogs(true)
    setLogsText('')
    try {
      const data = await getHuggingFaceJobLogs(jobName, namespace)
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
        const data = await getHuggingFaceJobLogs(logsFor, namespace)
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

  const handleDeployFromJob = (j: HfJob) => {
    setOpenActionsFor(null)
    const path = mountPathFromJob(j)
    if (!path || !j.pvc_name) {
      setError('Cannot deploy: missing PVC or path for this job.')
      return
    }
    navigate('/inference/models/deploy', {
      state: {
        prefill: {
          hf_repo_id: j.repo_id || '',
          model_pvc_name: j.pvc_name,
          model_name: path,
          repo_label: j.repo_id || j.name,
        },
      },
    })
  }

  const handleDeleteJob = async (jobName: string) => {
    if (
      !window.confirm(
        `Delete download job "${jobName}"? This will also delete its model volume (PVC).`,
      )
    )
      return
    setOpenActionsFor(null)
    setError(null)
    setDeletingJob(jobName)
    try {
      await deleteHuggingFaceJob(jobName, namespace)
      await refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Delete failed'))
    } finally {
      setDeletingJob(null)
    }
  }

  const handleStopJob = async (jobName: string) => {
    if (
      !window.confirm(
        `Stop download job "${jobName}" now? This will also delete its model volume (PVC).`,
      )
    )
      return
    setOpenActionsFor(null)
    setError(null)
    setStoppingJob(jobName)
    try {
      await stopHuggingFaceJob(jobName, namespace)
      await refreshJobs()
    } catch (e) {
      setError(getErrorMessage(e, 'Stop failed'))
    } finally {
      setStoppingJob(null)
    }
  }

  return (
    <div className="page-container overview-with-spacing hf-page">
      <div className="page-header hf-page-header">
        <h1>HuggingFace</h1>
        <p className="page-description hf-page-lead">
          Each repo gets its own volume (PVC). After the volume is{' '}
          <strong>Bound</strong>, deploy from{' '}
          <Link to="/inference/models">Inference → Models</Link> — that page is
          also where you delete downloaded model volumes to free storage.
        </p>
      </div>

      <div className="page-content components-content hf-page-content">
        {error && <div className="deploy-error hf-page-alert">{error}</div>}
        {message && (
          <div className="gpu-operator-ok hf-page-alert">{message}</div>
        )}

        <section className="hf-card hf-download-card">
          <div className="hf-card-header">
            <h2 className="hf-card-title">Download snapshot</h2>
            <p className="hf-card-sub">
              Pull a model from HuggingFace into a dedicated PVC in the{' '}
              <code>inference</code> namespace.
            </p>
          </div>
          <form className="hf-download-form" onSubmit={handleDownload}>
            <div className="hf-form-grid">
              <div className="form-group">
                <label htmlFor="hf_repo">Repo id *</label>
                <input
                  id="hf_repo"
                  value={repoId}
                  onChange={(e) => setRepoId(e.target.value)}
                  placeholder="e.g. Qwen/Qwen3.5-0.8B"
                  required
                />
              </div>
              <div className="form-group">
                <label htmlFor="hf_rev">Revision (optional)</label>
                <input
                  id="hf_rev"
                  value={revision}
                  onChange={(e) => setRevision(e.target.value)}
                  placeholder="branch, tag, or commit"
                />
              </div>
              <div className="form-group">
                <label htmlFor="hf_st">PVC storage size *</label>
                <input
                  id="hf_st"
                  value={storageSize}
                  onChange={(e) => setStorageSize(e.target.value)}
                  placeholder="e.g. 50Gi"
                  required
                />
                <span className="form-hint">
                  Requested capacity for the new PVC
                </span>
              </div>
              <div className="form-group">
                <label htmlFor="hf_sc">StorageClass (optional)</label>
                <input
                  id="hf_sc"
                  value={storageClassName}
                  onChange={(e) => setStorageClassName(e.target.value)}
                  placeholder="Cluster default if empty"
                />
              </div>
              <div className="form-group hf-form-grid--full">
                <label htmlFor="hf_tok">HuggingFace token (optional)</label>
                <input
                  id="hf_tok"
                  type="password"
                  value={hfToken}
                  onChange={(e) => setHfToken(e.target.value)}
                  autoComplete="off"
                  placeholder="For gated / private models"
                />
              </div>
            </div>
            <div className="hf-card-actions">
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? 'Starting…' : 'Start download job'}
              </button>
            </div>
          </form>
        </section>

        <div className="hf-deploy-next-callout hf-card">
          <p className="hf-deploy-next-text">
            When the download finishes and the PVC is <strong>Bound</strong>,
            open{' '}
            <Link to="/inference/models" className="hf-deploy-next-link">
              Models
            </Link>{' '}
            to deploy or delete downloaded volumes for cleanup — you will only
            see ready-to-use volumes there.
          </p>
        </div>

        <section className="hf-card hf-jobs-card">
          <div className="hf-card-header">
            <h2 className="hf-card-title">Download jobs</h2>
            <p className="hf-card-sub">
              Snapshot download Jobs for HuggingFace repos (newest first).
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
                    <th>Repo</th>
                    <th>Job</th>
                    <th>PVC</th>
                    <th>Size</th>
                    <th>Status</th>
                    <th>Created</th>
                    <th className="hf-jobs-actions-col" aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {jobs.map((j) => (
                    <tr key={j.name}>
                      <td className="hf-cell-repo">{j.repo_id || '—'}</td>
                      <td
                        className="hf-cell-mono hf-job-name-cell"
                        title={j.name}
                      >
                        {j.name}
                      </td>
                      <td className="hf-cell-mono">{j.pvc_name || '—'}</td>
                      <td>{formatSize(j)}</td>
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
                                ? 'Stop this download job'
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
                                  disabled={!j.pvc_name || !mountPathFromJob(j)}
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

export default HuggingFacePage
