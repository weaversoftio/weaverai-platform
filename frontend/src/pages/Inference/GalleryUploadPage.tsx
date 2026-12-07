import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import {
  completeMultipartUpload,
  createOperationProgressReporter,
  getInferenceModelSourceNodes,
  getModelGallery,
  getModelUploadCapabilities,
  getModelUploadOperationHistory,
  getModelUploadOperations,
  presignModelUpload,
  startModelImport,
  uploadPartsMultipart,
  uploadToS3,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import { formatBytes } from '@/utils/formatBytes'
import type { ModelImportOperation } from '@/types/domain'
import { validateGalleryK8sName, GALLERY_NAME_HINT } from './galleryName'
import CopyButton from '@/components/CopyButton/CopyButton'
import '../Cluster/Page.css'
import './Inference.css'

interface NodeSourceData {
  gpu_nodes: string[]
  all_nodes: string[]
  no_gpu_fallback: boolean
}

type UploadPhase =
  | 'idle'
  | 'uploading'
  | 'extracting'
  | 'verifying'
  | 'finalizing'

function nodePhaseVerb(phase: UploadPhase): string {
  if (phase === 'extracting') return 'Extracting on node'
  if (phase === 'verifying') return 'Verifying on node'
  if (phase === 'finalizing') return 'Finalizing on node'
  return 'Working on node'
}

function formatNodeProgressLabel(phase: UploadPhase, pct: number | null): string {
  const verb = nodePhaseVerb(phase)
  if (pct == null || Number.isNaN(pct)) return verb
  const clamped = Math.max(0, Math.min(100, Math.round(pct)))
  const left = Math.max(0, 100 - clamped)
  return `${verb} — ${clamped}% done (${left}% left)`
}

function applyOperationToUploadUi(
  match: ModelImportOperation,
  ctx: {
    basePath: string
    navigate: (path: string) => void
    setUploadError: (v: string | null) => void
    setUploadBusy: (v: boolean) => void
    setUploadPhase: (v: UploadPhase) => void
    setUploadLabel: (v: string) => void
    setActiveOperationId: (v: number | null) => void
    setUploadMessage: (v: string | null) => void
    setUploadFile: (v: File | null) => void
    setUploadName: (v: string) => void
    setUploadProgress: (v: number) => void
    setExtractProgress: (v: number | null) => void
  },
): boolean {
  if (match.status === 'failed') {
    ctx.setUploadError(
      match.error || 'Import failed on the node — see Gallery imports.',
    )
    ctx.setUploadBusy(false)
    ctx.setUploadPhase('idle')
    ctx.setUploadLabel('')
    ctx.setActiveOperationId(null)
    return true
  }
  if (match.status === 'completed' || match.status === 'cancelled') {
    const dest = `${ctx.basePath}/${match.gallery_model_name}`
    ctx.setUploadMessage(
      match.status === 'completed'
        ? `Imported "${match.gallery_model_name}" to ${dest}.`
        : `Import of "${match.gallery_model_name}" was cancelled.`,
    )
    ctx.setUploadFile(null)
    ctx.setUploadName('')
    ctx.setUploadProgress(100)
    ctx.setExtractProgress(100)
    ctx.setUploadBusy(false)
    ctx.setUploadPhase('idle')
    ctx.setUploadLabel('')
    ctx.setActiveOperationId(null)
    if (match.status === 'completed') {
      setTimeout(() => {
        ctx.navigate('/inference/model-gallery')
      }, 800)
    }
    return true
  }

  if (
    match.phase === 'extracting' ||
    match.phase === 'verifying' ||
    match.phase === 'finalizing' ||
    match.phase === 'uploading'
  ) {
    if (match.phase === 'uploading') {
      ctx.setUploadPhase('uploading')
      ctx.setUploadLabel('Uploading to ephemeral storage')
    } else {
      const phase = match.phase as UploadPhase
      ctx.setUploadPhase(phase)
      const pct =
        typeof match.progress_percent === 'number'
          ? match.progress_percent
          : null
      if (pct != null) {
        ctx.setExtractProgress(pct)
      } else if (phase === 'verifying') {
        ctx.setExtractProgress(85)
      } else if (phase === 'finalizing') {
        ctx.setExtractProgress(95)
      }
      ctx.setUploadLabel(formatNodeProgressLabel(phase, pct))
    }
  }
  return false
}

const GalleryUploadPage = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const prefillState = (location.state as { node?: string; name?: string }) || {}
  const preselected = (prefillState.node || '').trim()

  const [nodeSource, setNodeSource] = useState<NodeSourceData>({
    gpu_nodes: [],
    all_nodes: [],
    no_gpu_fallback: false,
  })
  const [selectedNode, setSelectedNode] = useState(preselected)
  const [basePath, setBasePath] = useState('/srv/weaver/models')
  const [diskFree, setDiskFree] = useState<number | null>(null)
  const [uploadName, setUploadName] = useState(prefillState.name || '')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadBusy, setUploadBusy] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [uploadBytesLoaded, setUploadBytesLoaded] = useState(0)
  const [uploadBytesTotal, setUploadBytesTotal] = useState(0)
  const [extractProgress, setExtractProgress] = useState<number | null>(null)
  const [activeOperationId, setActiveOperationId] = useState<number | null>(
    null,
  )
  const [uploadPhase, setUploadPhase] = useState<UploadPhase>('idle')
  const [uploadLabel, setUploadLabel] = useState('')
  const [uploadMessage, setUploadMessage] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [ephemeralConfigured, setEphemeralConfigured] = useState<
    boolean | null
  >(null)
  const [ephemeralReason, setEphemeralReason] = useState('')
  const [nodesLoading, setNodesLoading] = useState(true)
  const [nodesError, setNodesError] = useState<string | null>(null)
  const errorRef = useRef<HTMLDivElement | null>(null)
  const sawNodeImportRef = useRef(false)

  useEffect(() => {
    if (uploadError) {
      errorRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }
  }, [uploadError])

  const nodeOptions =
    (nodeSource.no_gpu_fallback
      ? nodeSource.all_nodes
      : nodeSource.gpu_nodes) || nodeSource.all_nodes

  const diskBlocked =
    Boolean(uploadFile) &&
    diskFree != null &&
    uploadFile != null &&
    diskFree < uploadFile.size * 2

  useEffect(() => {
    getModelUploadCapabilities()
      .then((caps) => {
        setEphemeralConfigured(Boolean(caps.ephemeral_s3_configured))
        setEphemeralReason(caps.ephemeral_s3_reason || '')
      })
      .catch(() => {
        setEphemeralConfigured(false)
        setEphemeralReason('Could not load upload capabilities')
      })
  }, [])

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
    if (!uploadBusy) {
      sawNodeImportRef.current = false
      return undefined
    }
    const poll = async () => {
      try {
        const data = await getModelUploadOperations()
        let match = (data.operations || []).find((op) => {
          if (activeOperationId != null) return op.id === activeOperationId
          return (
            op.gallery_model_name === uploadName.trim() &&
            op.target_node === selectedNode
          )
        })

        if (
          match &&
          (match.phase === 'extracting' ||
            match.phase === 'verifying' ||
            match.phase === 'finalizing')
        ) {
          sawNodeImportRef.current = true
        }

        // Completed ops leave the live list — check history so the bar can finish.
        if (!match && (activeOperationId != null || sawNodeImportRef.current)) {
          const hist = await getModelUploadOperationHistory()
          match = (hist.operations || []).find((op) => {
            if (activeOperationId != null) return op.id === activeOperationId
            return (
              op.gallery_model_name === uploadName.trim() &&
              op.target_node === selectedNode
            )
          })
        }

        if (!match) return

        applyOperationToUploadUi(match, {
          basePath,
          navigate,
          setUploadError,
          setUploadBusy,
          setUploadPhase,
          setUploadLabel,
          setActiveOperationId,
          setUploadMessage,
          setUploadFile,
          setUploadName,
          setUploadProgress,
          setExtractProgress,
        })
      } catch {
        /* ignore */
      }
    }
    poll()
    const id = window.setInterval(poll, 3000)
    return () => window.clearInterval(id)
  }, [
    uploadBusy,
    uploadName,
    selectedNode,
    activeOperationId,
    basePath,
    navigate,
  ])

  useEffect(() => {
    if (!selectedNode) return
    getModelGallery(selectedNode, false)
      .then((data) => {
        setBasePath(data.base_path || '/srv/weaver/models')
        setDiskFree(data.disk_free_bytes ?? null)
      })
      .catch(() => undefined)
  }, [selectedNode])

  const handleUpload = async () => {
    if (!uploadFile || !uploadName.trim() || !selectedNode) return
    const nameError = validateGalleryK8sName(uploadName, 'Model name')
    if (nameError) {
      setUploadError(nameError)
      return
    }
    if (ephemeralConfigured === false) {
      setUploadError(
        ephemeralReason ||
          'Configure Model Gallery ephemeral storage under Management → Platform.',
      )
      return
    }
    if (diskBlocked) {
      setUploadError(
        `Not enough disk space on ${selectedNode}. Need about ${formatBytes(uploadFile.size * 2)} free.`,
      )
      return
    }
    setUploadBusy(true)
    setUploadProgress(0)
    setUploadBytesLoaded(0)
    setUploadBytesTotal(uploadFile.size)
    setExtractProgress(null)
    setActiveOperationId(null)
    sawNodeImportRef.current = false
    setUploadPhase('uploading')
    setUploadLabel('Requesting upload URL')
    setUploadMessage(null)
    setUploadError(null)
    try {
      const modelName = uploadName.trim()
      const caps = await getModelUploadCapabilities()
      if (!caps.ephemeral_s3_configured) {
        throw new Error(
          caps.ephemeral_s3_reason ||
            'Configure Model Gallery ephemeral storage under Management → Platform.',
        )
      }

      const setPct = (pct: number) => {
        setUploadProgress(pct)
        setUploadBytesLoaded(Math.round((pct / 100) * uploadFile.size))
      }

      setUploadLabel('Uploading to ephemeral storage')
      const presign = await presignModelUpload({
        filename: uploadFile.name,
        size_bytes: uploadFile.size,
        destination: 'gallery',
        gallery_model_name: modelName,
        target_node: selectedNode,
      })
      if (presign.operation_id != null) {
        setActiveOperationId(presign.operation_id)
      }
      const remoteProgress = createOperationProgressReporter(presign.operation_id)
      const setPctAndRemote = (pct: number) => {
        setPct(pct)
        remoteProgress.report(pct)
      }

      if (presign.mode === 'single') {
        if (!presign.url) {
          throw new Error('Server did not return an upload URL')
        }
        await uploadToS3(presign.url, uploadFile, setPctAndRemote)
      } else {
        if (!presign.parts || !presign.upload_id || !presign.part_size_bytes) {
          throw new Error('Server did not return multipart upload details')
        }
        const parts = await uploadPartsMultipart(
          presign.parts,
          uploadFile,
          presign.part_size_bytes,
          setPctAndRemote,
        )
        setUploadLabel('Finalizing multipart upload')
        await completeMultipartUpload({
          bucket: presign.bucket,
          object_key: presign.object_key,
          upload_id: presign.upload_id,
          destination: 'gallery',
          parts,
        })
      }

      await remoteProgress.flush(100)
      setUploadProgress(100)
      setUploadLabel('Starting import Job on node')
      setUploadPhase('extracting')
      const result = await startModelImport({
        bucket: presign.bucket,
        object_key: presign.object_key,
        name: modelName,
        namespace: 'inference',
        destination_kind: 'gallery',
        target_node: selectedNode,
        delete_source_after_import: false,
        operation_id: presign.operation_id,
      })
      if (result.operation_id != null) {
        setActiveOperationId(result.operation_id)
      }
      setUploadLabel(
        result.message ||
          'Import accepted — extract continues on the node (see progress below or on Models).',
      )
      setUploadMessage(
        `Import started for "${modelName}". You can leave this page — progress continues under Models → Gallery imports.`,
      )
    } catch (err) {
      setUploadError(getErrorMessage(err, 'Upload/import failed'))
      setUploadBusy(false)
      setUploadLabel('')
      setUploadPhase('idle')
      setActiveOperationId(null)
    }
  }

  const uploadNameError = uploadName.trim()
    ? validateGalleryK8sName(uploadName, 'Model name')
    : 'Model name is required'

  const uploadDisabled =
    uploadBusy ||
    !uploadFile ||
    Boolean(uploadNameError) ||
    !selectedNode ||
    diskBlocked ||
    ephemeralConfigured === false

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Upload model</h1>
        <p className="page-description">
          Stage a verified model archive on a GPU node via ephemeral S3, then
          deploy it from the{' '}
          <Link to="/inference/model-gallery">Model Gallery</Link>.
        </p>
      </div>
      <div className="page-content components-content">
        {ephemeralConfigured === false && (
          <div className="gpu-operator-warning" role="alert">
            {ephemeralReason ||
              'Model Gallery ephemeral S3 is not configured.'}{' '}
            Open{' '}
            <Link to="/management?tab=platform">Management → Platform</Link> to
            set the bucket, endpoints, and keys.
          </div>
        )}

        <section className="inference-downloaded-section">
          <h2 className="inference-section-title">Archive contract</h2>
          <p className="inference-section-lead">
            Pack Hugging Face-style weights as <code>.tar.gz</code> (also{' '}
            <code>.tgz</code>, <code>.tar</code>, or <code>.zip</code>). The
            browser uploads directly to the ephemeral bucket; a Job on the node
            pulls, verifies, and stages under the gallery path.
          </p>
          <ul className="inference-gallery-contract">
            <li>
              <code>config.json</code> at the archive root (or in a single
              subdirectory) with <code>model_type</code> or{' '}
              <code>architectures</code>
            </li>
            <li>
              Readable weight files: <code>*.safetensors</code> preferred.
              Sharded models need a complete{' '}
              <code>model.safetensors.index.json</code>
            </li>
            <li>
              Tokenizer files recommended: <code>tokenizer.json</code> /{' '}
              <code>tokenizer_config.json</code> / <code>tokenizer.model</code>
            </li>
            <li>
              Model name is a Kubernetes-safe slug: lowercase letters, numbers,
              hyphens, max 63 characters
            </li>
          </ul>
          <pre className="inference-gallery-contract-example">{`tar czf bge-m3.tar.gz -C /path/to/bge-m3 .`}</pre>
          <CopyButton
            text="tar czf bge-m3.tar.gz -C /path/to/bge-m3 ."
            label="Copy command"
          />
        </section>

        <section className="inference-downloaded-section">
          <h2 className="inference-section-title">Upload</h2>
          <div className="form-group">
            <label htmlFor="gallery-upload-node">Node</label>
            <select
              id="gallery-upload-node"
              className="form-control"
              value={selectedNode}
              onChange={(e) => setSelectedNode(e.target.value)}
              disabled={uploadBusy || nodesLoading || nodeOptions.length === 0}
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
              <div className="form-hint" role="alert">
                Couldn&apos;t load GPU nodes{' '}
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => loadNodes()}
                >
                  Retry
                </button>
              </div>
            )}
            {diskFree != null && (
              <span className="form-hint">
                Free disk on node: {formatBytes(diskFree)}
              </span>
            )}
          </div>
          <div className="form-group">
            <label htmlFor="gallery-upload-name">Model name</label>
            <input
              id="gallery-upload-name"
              className="form-control"
              value={uploadName}
              onChange={(e) => setUploadName(e.target.value)}
              placeholder="bge-m3"
              disabled={uploadBusy}
              aria-invalid={Boolean(uploadName.trim() && uploadNameError)}
            />
            <span className="form-hint">
              {uploadName.trim() && uploadNameError
                ? uploadNameError
                : GALLERY_NAME_HINT}
            </span>
          </div>
          <div className="form-group">
            <label htmlFor="gallery-upload-file">Archive file</label>
            <input
              id="gallery-upload-file"
              type="file"
              accept=".tar.gz,.tgz,.tar,.zip"
              onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
              disabled={uploadBusy}
            />
            <span className="form-hint">
              Uploaded to ephemeral S3, then imported by a Job on the node.
            </span>
          </div>
          {diskBlocked && (
            <div className="gpu-operator-warning" role="alert">
              Not enough disk space: free {formatBytes(diskFree || 0)}, archive{' '}
              {formatBytes(uploadFile?.size || 0)}. Need roughly 2× the archive
              size.
            </div>
          )}
          {uploadBusy && (
            <div className="inference-upload-progress" role="status">
              <ol className="inference-phase-list">
                {(
                  [
                    ['uploading', 'Uploading'],
                    ['extracting', 'Extracting'],
                    ['verifying', 'Verifying'],
                    ['finalizing', 'Finalizing'],
                  ] as const
                ).map(([id, label]) => {
                  const order = [
                    'uploading',
                    'extracting',
                    'verifying',
                    'finalizing',
                  ]
                  const current = order.indexOf(uploadPhase)
                  const idx = order.indexOf(id)
                  const cls =
                    idx < current
                      ? ' is-done'
                      : idx === current
                        ? ' is-active'
                        : ''
                  return (
                    <li key={id} className={`inference-phase-step${cls}`}>
                      {label}
                    </li>
                  )
                })}
              </ol>
              <div className="inference-upload-progress-meta">
                <span>{uploadLabel || 'Uploading'}…</span>
                {uploadPhase === 'uploading' && (
                  <span>
                    {uploadProgress}% done
                    {uploadBytesTotal > 0
                      ? ` · ${Math.max(0, 100 - uploadProgress)}% left (${formatBytes(uploadBytesLoaded)} / ${formatBytes(uploadBytesTotal)})`
                      : ` · ${Math.max(0, 100 - uploadProgress)}% left`}
                  </span>
                )}
                {uploadPhase !== 'uploading' &&
                  uploadPhase !== 'idle' &&
                  extractProgress != null && (
                    <span>
                      {extractProgress}% done ·{' '}
                      {Math.max(0, 100 - extractProgress)}% left
                    </span>
                  )}
              </div>
              <div className="inference-upload-progress-bar">
                <div
                  className="inference-upload-progress-fill"
                  style={{
                    width: `${
                      uploadPhase === 'uploading'
                        ? uploadProgress
                        : extractProgress != null
                          ? extractProgress
                          : uploadPhase === 'verifying'
                            ? 85
                            : uploadPhase === 'finalizing'
                              ? 95
                              : 0
                    }%`,
                  }}
                />
              </div>
              <p className="form-hint" style={{ marginTop: 8 }}>
                After upload, download/extract/verify continue on the node with
                live percent. Progress also appears under{' '}
                <Link to="/inference/models#gallery-imports">
                  Models → Gallery imports
                </Link>
                .
              </p>
            </div>
          )}
          {uploadMessage && (
            <div className="gpu-operator-success" role="status">
              {uploadMessage}
            </div>
          )}
          {uploadError && (
            <div className="gpu-operator-warning" role="alert" ref={errorRef}>
              {uploadError}
            </div>
          )}
          <div className="form-actions" style={{ marginTop: 16 }}>
            <button
              type="button"
              className="btn-primary"
              disabled={uploadDisabled}
              onClick={handleUpload}
            >
              {uploadBusy ? 'Working…' : 'Upload & verify'}
            </button>
            <Link to="/inference/model-gallery" className="btn-secondary">
              Back to gallery
            </Link>
          </div>
        </section>
      </div>
    </div>
  )
}

export default GalleryUploadPage
