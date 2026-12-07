import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  getInferenceModelSourceNodes,
  getModelGallery,
  getModelGalleryNodeCapacity,
  getModelUploadJobs,
  deleteModelGalleryEntry,
} from '../../services/api'
import type { ModelGalleryEntry, NodeGpuCapacity } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'
import { formatNodeGpuCapacitySummary } from '@/utils/gpuCapacity'
import { formatBytes } from '@/utils/formatBytes'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import CopyButton from '@/components/CopyButton/CopyButton'
import '../Cluster/Page.css'
import './Inference.css'

interface NodeSourceData {
  gpu_nodes: string[]
  all_nodes: string[]
  no_gpu_fallback: boolean
}

function formatParams(value?: number | null): string {
  if (value == null || !Number.isFinite(value) || value <= 0) return '—'
  if (value >= 1e9) return `${(value / 1e9).toFixed(1)}B`
  if (value >= 1e6) return `${(value / 1e6).toFixed(1)}M`
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}K`
  return String(value)
}

const ModelGalleryPage = () => {
  const navigate = useNavigate()
  const confirm = useConfirm()
  const [nodeSource, setNodeSource] = useState<NodeSourceData>({
    gpu_nodes: [],
    all_nodes: [],
    no_gpu_fallback: false,
  })
  const [selectedNode, setSelectedNode] = useState('')
  const [models, setModels] = useState<ModelGalleryEntry[]>([])
  const [basePath, setBasePath] = useState('/srv/weaver/models')
  const [diskTotal, setDiskTotal] = useState<number | null>(null)
  const [diskFree, setDiskFree] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [removeFeedback, setRemoveFeedback] = useState<{
    kind: 'error' | 'success'
    message: string
  } | null>(null)
  const [importingModels, setImportingModels] = useState<Set<string>>(new Set())
  const [deletingModels, setDeletingModels] = useState<Set<string>>(new Set())
  const [modelSearch, setModelSearch] = useState('')
  const [expandedReport, setExpandedReport] = useState<string | null>(null)
  const [nodeGpuCapacity, setNodeGpuCapacity] =
    useState<NodeGpuCapacity | null>(null)
  const [nodeCapacityLoading, setNodeCapacityLoading] = useState(false)
  const [nodesLoading, setNodesLoading] = useState(true)
  const [nodesError, setNodesError] = useState<string | null>(null)

  const nodeOptions =
    (nodeSource.no_gpu_fallback
      ? nodeSource.all_nodes
      : nodeSource.gpu_nodes) || nodeSource.all_nodes

  const diskUsed =
    diskTotal != null && diskFree != null
      ? Math.max(0, diskTotal - diskFree)
      : null
  const diskPct =
    diskTotal && diskUsed != null
      ? Math.min(100, (diskUsed / diskTotal) * 100)
      : 0

  const loadGallery = useCallback(
    async (silent = false) => {
      if (!selectedNode) return
      try {
        if (silent) setRefreshing(true)
        else setLoading(true)
        setError(null)
        const data = await getModelGallery(selectedNode, !silent)
        setModels(data.models || [])
        setBasePath(data.base_path || '/srv/weaver/models')
        setDiskTotal(data.disk_total_bytes ?? null)
        setDiskFree(data.disk_free_bytes ?? null)
      } catch (err) {
        setError(getErrorMessage(err, 'Failed to load model gallery'))
        setModels([])
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [selectedNode],
  )

  const filteredModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase()
    if (!q) return models
    return models.filter((m) => {
      const haystack = [
        m.name,
        m.directory_name,
        m.host_path,
        m.verification?.status,
        m.metadata?.model_type,
        ...(m.weight_files || []),
        ...(m.validation_errors || []),
        ...(m.verification?.warnings || []),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      return haystack.includes(q)
    })
  }, [models, modelSearch])

  const loadNodes = useCallback(() => {
    setNodesLoading(true)
    setNodesError(null)
    getInferenceModelSourceNodes()
      .then((data) => {
        const gpuNodes = data?.gpu_nodes || []
        const allNodes = data?.all_nodes || []
        const fallback = !!data?.no_gpu_fallback
        const defaultNode = (fallback ? allNodes : gpuNodes)[0] || ''
        setNodeSource({
          gpu_nodes: gpuNodes,
          all_nodes: allNodes,
          no_gpu_fallback: fallback,
        })
        setSelectedNode((prev) => prev || defaultNode)
      })
      .catch((err) => {
        setNodesError(getErrorMessage(err, "Couldn't load GPU nodes"))
        setNodeSource({ gpu_nodes: [], all_nodes: [], no_gpu_fallback: false })
      })
      .finally(() => setNodesLoading(false))
  }, [])

  useEffect(() => {
    loadNodes()
  }, [loadNodes])

  useEffect(() => {
    if (selectedNode) {
      loadGallery()
    } else {
      setLoading(false)
      setModels([])
    }
    setModelSearch('')
    setRemoveFeedback(null)
  }, [selectedNode, loadGallery])

  useEffect(() => {
    if (!selectedNode) {
      setNodeGpuCapacity(null)
      return
    }
    setNodeCapacityLoading(true)
    getModelGalleryNodeCapacity(selectedNode)
      .then((data) => setNodeGpuCapacity(data.nodes?.[0] ?? null))
      .catch(() => setNodeGpuCapacity(null))
      .finally(() => setNodeCapacityLoading(false))
  }, [selectedNode])

  useEffect(() => {
    if (!selectedNode) return undefined
    const pollImports = async () => {
      try {
        const data = await getModelUploadJobs('inference')
        const names = new Set<string>()
        for (const job of data.jobs || []) {
          if ((job.destination_kind || '') !== 'gallery') continue
          if ((job.target_node || '') !== selectedNode) continue
          const st = (job.status || '').toLowerCase()
          if (st === 'active' || st === 'pending') {
            if (job.gallery_model_name) names.add(job.gallery_model_name)
          }
        }
        setImportingModels(names)
        if (names.size > 0) loadGallery(true)
      } catch {
        /* ignore */
      }
    }
    pollImports()
    const id = setInterval(pollImports, 8000)
    return () => clearInterval(id)
  }, [selectedNode, loadGallery])

  const deployModel = (entry: ModelGalleryEntry) => {
    navigate('/inference/model-gallery/deploy', {
      state: {
        prefill: {
          gallery_model_name: entry.directory_name,
          target_node: selectedNode,
          name: entry.directory_name,
          host_path: entry.host_path,
          model_context: entry.metadata?.max_position_embeddings ?? undefined,
          weight_bytes:
            entry.metadata?.weight_bytes ?? entry.size_bytes ?? undefined,
          model_type: entry.metadata?.model_type ?? undefined,
        },
      },
    })
  }

  const requestRemove = async (entry: ModelGalleryEntry) => {
    const ok = await confirm({
      title: 'Remove staged model',
      message: `Remove staged files for ${entry.name || entry.directory_name} from ${selectedNode}? Serving deployments are not deleted.`,
      confirmLabel: 'Remove from node',
      cancelLabel: 'Cancel',
      danger: true,
    })
    if (!ok || !selectedNode) return
    const label = entry.name || entry.directory_name
    setDeletingModels((prev) => new Set(prev).add(entry.directory_name))
    setRemoveFeedback(null)
    setError(null)
    try {
      const result = await deleteModelGalleryEntry(
        entry.directory_name,
        selectedNode,
      )
      setRemoveFeedback({
        kind: 'success',
        message: result.message || `Removed "${label}" from disk`,
      })
      await loadGallery(true)
    } catch (err) {
      setRemoveFeedback({
        kind: 'error',
        message: getErrorMessage(err, 'Failed to remove model'),
      })
    } finally {
      setDeletingModels((prev) => {
        const next = new Set(prev)
        next.delete(entry.directory_name)
        return next
      })
    }
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Model Gallery</h1>
        <p className="page-description">
          Model weights staged on GPU nodes under <code>{basePath}</code>.{' '}
          <Link to="/inference/models">View serving deployments</Link>.
        </p>
        <div style={{ marginTop: 12 }}>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!selectedNode}
            onClick={() =>
              navigate('/inference/model-gallery/upload', {
                state: { node: selectedNode },
              })
            }
          >
            Upload model
          </button>
        </div>
      </div>

      <div className="page-content components-content inference-models-page">
        {error && (
          <div className="inference-error-block" role="alert">
            <div>{error}</div>
            <CopyButton text={error} label="Copy error" />
          </div>
        )}

        <section className="inference-downloaded-section">
          <div className="inference-gallery-node-bar">
            <h2 className="inference-section-title">Node</h2>
            <div className="inference-gallery-node-controls">
              <select
                className="form-control inference-gallery-node-select"
                value={selectedNode}
                onChange={(e) => setSelectedNode(e.target.value)}
                disabled={nodesLoading || nodeOptions.length === 0}
              >
                {nodesLoading ? (
                  <option value="">Loading GPU nodes…</option>
                ) : nodesError ? (
                  <option value="">Couldn't load GPU nodes</option>
                ) : nodeOptions.length === 0 ? (
                  <option value="">No GPU nodes found</option>
                ) : (
                  nodeOptions.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))
                )}
              </select>
              {nodesError && (
                <>
                  <p className="inference-section-meta" role="alert">
                    Couldn&apos;t load GPU nodes
                  </p>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => loadNodes()}
                  >
                    Retry
                  </button>
                </>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!selectedNode || refreshing}
                onClick={() => loadGallery(true)}
              >
                {refreshing ? 'Refreshing…' : 'Refresh'}
              </button>
              {selectedNode && (
                <p className="inference-section-meta inference-gallery-gpu-capacity">
                  {nodeCapacityLoading
                    ? 'Loading GPU capacity…'
                    : formatNodeGpuCapacitySummary(nodeGpuCapacity)}
                </p>
              )}
            </div>
            {diskTotal != null && diskFree != null && (
              <div
                className="inference-disk-meter"
                title="Gallery disk on this node"
              >
                <div className="inference-disk-meter-track">
                  <div
                    className="inference-disk-meter-bar"
                    style={{ width: `${diskPct}%` }}
                  />
                </div>
                <p className="inference-section-meta">
                  Disk {formatBytes(diskUsed)} used · {formatBytes(diskFree)}{' '}
                  free of {formatBytes(diskTotal)}
                </p>
              </div>
            )}
          </div>
        </section>

        <section className="inference-downloaded-section">
          <div className="inference-section-header inference-gallery-section-header">
            <div>
              <h2 className="inference-section-title">Staged models</h2>
              {!loading && models.length > 0 && (
                <p className="inference-section-subtitle">
                  {filteredModels.length === models.length
                    ? `${models.length} model${models.length === 1 ? '' : 's'} on ${selectedNode}`
                    : `${filteredModels.length} of ${models.length} models`}
                  {' · '}
                  Remove deletes staged files from the node folder only — not
                  serving deployments.
                </p>
              )}
            </div>
            {!loading && models.length > 0 && (
              <input
                type="search"
                className="form-control inference-gallery-search"
                value={modelSearch}
                onChange={(e) => setModelSearch(e.target.value)}
                placeholder="Search by name, type, or status…"
                aria-label="Search staged models"
              />
            )}
          </div>
          {removeFeedback && (
            <div
              className={`inference-upload-message inference-upload-message-${removeFeedback.kind === 'success' ? 'success' : 'error'}`}
              role={removeFeedback.kind === 'success' ? 'status' : 'alert'}
            >
              {removeFeedback.message}
            </div>
          )}
          {loading ? (
            <p className="inference-empty-hint">Loading gallery…</p>
          ) : models.length === 0 ? (
            <div className="inference-empty inference-empty--compact">
              <p>No staged models on this node yet.</p>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() =>
                  navigate('/inference/model-gallery/upload', {
                    state: { node: selectedNode },
                  })
                }
              >
                Upload model
              </button>
            </div>
          ) : filteredModels.length === 0 ? (
            <div className="inference-empty inference-empty--compact">
              <p>No models match &ldquo;{modelSearch.trim()}&rdquo;.</p>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setModelSearch('')}
              >
                Clear search
              </button>
            </div>
          ) : (
            <div className="inference-gallery-grid-wrap">
              <div className="inference-gallery-grid">
                {filteredModels.map((m) => {
                  const importing = importingModels.has(m.directory_name)
                  const deleting = deletingModels.has(m.directory_name)
                  const blocked = !importing && !m.valid
                  const errorBits =
                    m.verification?.errors || m.validation_errors || []
                  const warningBits = m.verification?.warnings || []
                  const notesOpen = expandedReport === m.directory_name
                  const architecture = m.metadata?.architectures?.[0]
                  const context = m.metadata?.max_position_embeddings
                  const serving = m.deployments || []
                  const fitStatus = m.fit?.status
                  const tone = importing
                    ? ' is-importing'
                    : blocked
                      ? ' is-blocked'
                      : ''
                  return (
                    <article
                      key={m.directory_name}
                      className={`inference-gallery-card${tone}${deleting ? ' is-busy' : ''}`}
                      aria-busy={importing || deleting}
                    >
                      <header className="inference-gallery-card-head">
                        <h3
                          className="inference-gallery-card-name"
                          title={m.name}
                        >
                          {m.name}
                        </h3>
                        <div className="inference-gallery-pills">
                        {importing ? (
                          <span className="inference-gallery-pill is-importing">
                            Importing…
                          </span>
                        ) : blocked ? (
                          <span className="inference-gallery-pill is-blocked">
                            Can&rsquo;t deploy
                          </span>
                        ) : null}
                        {!importing && fitStatus && fitStatus !== 'unknown' && (
                          <span
                            className={`inference-gallery-pill is-fit-${fitStatus}`}
                            title={m.fit?.reason || undefined}
                          >
                            {fitStatus === 'fits'
                              ? 'Fits GPU'
                              : fitStatus === 'tight'
                                ? 'Tight fit'
                                : 'Won’t fit'}
                          </span>
                        )}
                        {serving.map((name) => (
                          <Link
                            key={name}
                            to="/inference/models"
                            state={{ highlight: name }}
                            className="inference-gallery-pill is-serving"
                          >
                            Serving as {name}
                          </Link>
                        ))}
                        </div>
                      </header>

                      <dl className="inference-gallery-card-stats">
                        <div className="inference-gallery-stat">
                          <dt>Type</dt>
                          <dd
                            title={
                              architecture
                                ? `Architecture: ${architecture}`
                                : undefined
                            }
                          >
                            {m.metadata?.model_type || '—'}
                          </dd>
                        </div>
                        <div className="inference-gallery-stat">
                          <dt>Params</dt>
                          <dd>{formatParams(m.metadata?.estimated_params)}</dd>
                        </div>
                        <div className="inference-gallery-stat">
                          <dt>Context</dt>
                          <dd>{context ? context.toLocaleString() : '—'}</dd>
                        </div>
                        <div className="inference-gallery-stat">
                          <dt>Size</dt>
                          <dd
                            title={
                              m.size_bytes != null
                                ? `${m.size_bytes.toLocaleString()} bytes`
                                : undefined
                            }
                          >
                            {formatBytes(m.size_bytes)}
                          </dd>
                        </div>
                      </dl>

                      <div className="inference-gallery-card-path">
                        <code title={m.host_path}>{m.host_path}</code>
                      </div>

                      {blocked && (
                        <div
                          className="inference-gallery-card-issue"
                          role="note"
                        >
                          <p className="inference-gallery-card-issue-title">
                            This model can&rsquo;t be deployed
                          </p>
                          <ul className="inference-verify-report">
                            {(errorBits.length
                              ? errorBits
                              : ['Model files are incomplete or unreadable.']
                            ).map((line) => (
                              <li key={line}>{line}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      {!blocked && notesOpen && warningBits.length > 0 && (
                        <div className="inference-gallery-card-notes">
                          <ul className="inference-verify-report">
                            {warningBits.map((line) => (
                              <li key={line}>{line}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      <footer className="inference-gallery-card-actions">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={blocked || importing || deleting}
                          onClick={() => deployModel(m)}
                        >
                          Deploy
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm inference-gallery-card-remove"
                          disabled={
                            importing ||
                            deleting ||
                            !selectedNode ||
                            serving.length > 0
                          }
                          title={
                            serving.length > 0
                              ? `In use by ${serving.join(', ')}`
                              : undefined
                          }
                          onClick={() => requestRemove(m)}
                        >
                          {deleting ? 'Removing…' : 'Remove'}
                        </button>
                        {serving.length > 0 && (
                          <p className="inference-section-meta">
                            In use by {serving.join(', ')} · Remove the running
                            deployment first.{' '}
                            <Link
                              to="/inference/models"
                              state={{ highlight: serving[0] }}
                            >
                              Open Models
                            </Link>
                          </p>
                        )}
                        {!blocked && !importing && warningBits.length > 0 && (
                          <button
                            type="button"
                            className="inference-gallery-notes-toggle"
                            onClick={() =>
                              setExpandedReport(
                                notesOpen ? null : m.directory_name,
                              )
                            }
                            aria-expanded={notesOpen}
                          >
                            {warningBits.length} note
                            {warningBits.length === 1 ? '' : 's'}
                          </button>
                        )}
                      </footer>
                    </article>
                  )
                })}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

export default ModelGalleryPage
