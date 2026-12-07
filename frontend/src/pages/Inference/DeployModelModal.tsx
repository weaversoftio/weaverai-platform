import React, { useState, useEffect, useMemo } from 'react'
import {
  deployInferenceModel,
  getGpuOperatorStatus,
  getGpuResources,
  getGatewayComponentStatus,
  getInferenceModelSourceNodes,
  getHuggingFaceModels,
} from '../../services/api'
import './Inference.css'
import vllmModelConfigFlags from './vllmModelConfigFlags'
import type { GpuResourcesResponse } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'

const DEFAULT_GPU_OPTIONS = [
  { value: 'nvidia.com/gpu', label: 'NVIDIA GPU (full)' },
  { value: 'amd.com/gpu', label: 'AMD GPU (full)' },
]

function formatResourceLabel(resource: string) {
  if (resource === 'nvidia.com/gpu') return 'NVIDIA GPU (full)'
  if (resource === 'amd.com/gpu') return 'AMD GPU (full)'
  const migMatch = resource.match(/nvidia\.com\/mig-(.+)/)
  if (migMatch) return `MIG ${migMatch[1]}`
  return resource
}

/** A single discovered indexed model file/directory row from the fast API path. */
interface DiscoveredModelFile {
  path: string
  [key: string]: unknown
}

/** A per-model-repo PVC discovered on the cluster. */
interface DiscoveredPvc {
  name: string
  hf_slug?: string
  repo_id?: string
  phase?: string
  storage_request?: string
  capacity?: string
  [key: string]: unknown
}

/** Row rendered in the "Choose model path" select — indexed file or synthetic PVC entry. */
interface RemoteModelOption {
  path: string
  name?: string
  kind?: string
  repo_id?: string
  pvc_name?: string
  hf_slug?: string
  _source?: string
  [key: string]: unknown
}

interface NodeSourceData {
  gpu_nodes: string[]
  all_nodes: string[]
  no_gpu_fallback: boolean
}

/** Minimal fields this component reads from the (untyped) GPU operator status endpoint. */
interface GpuOperatorStatusInfo {
  installed?: boolean
  status?: string
  message?: string
}

/** Prefill carried over from the HuggingFace/Models/Upload-model pages when deep-linking into this form. */
interface DeployModelPrefill {
  model_name?: string
  hf_repo_id?: string
  model_pvc_name?: string
  repo_label?: string
  /** Set to 'local' by the Upload-model page's hostPath-import "Deploy" link. */
  model_source?: string
  target_node?: string
  local_model_path?: string
  [key: string]: unknown
}

interface DeployFormData {
  model_source: string
  name: string
  model_name: string
  target_node: string
  local_model_path: string
  request_auth_token: string
  add_to_gateway: boolean
  gpu_resource: string
  gpu_count: number
  replicas: number
  namespace: string
  cpu_request: string
  cpu_limit: string
  memory_request: string
  memory_limit: string
  storage_size: string
  vllm_image: string
  inference_runtime: string
  context_window: number
  extra_args: string
  container_port: number
  service_port: number
  health_path: string
  liveness_initial_delay_seconds: number
  liveness_period_seconds: number
  liveness_failure_threshold: number
  readiness_initial_delay_seconds: number
  readiness_period_seconds: number
  readiness_failure_threshold: number
  shm_size_limit: string
  inject_max_model_len: boolean
  inject_llama_context: boolean
  inject_llama_n_gpu_layers: boolean
  n_gpu_layers: number
  inject_gpu_memory_utilization: boolean
  gpu_memory_utilization: string
  hf_repo_id: string
  model_pvc_name: string
}

interface DeployModelModalProps {
  onClose: () => void
  onSuccess?: (result?: unknown) => void
  embedded?: boolean
  onBack?: () => void
  initialPrefill?: DeployModelPrefill | null
}

const DeployModelModal = ({
  onClose,
  onSuccess,
  embedded = false,
  onBack,
  initialPrefill = null,
}: DeployModelModalProps) => {
  const [formData, setFormData] = useState<DeployFormData>({
    model_source: 'remote',
    name: '',
    model_name: '',
    target_node: '',
    local_model_path: '',
    request_auth_token: '',
    add_to_gateway: false,
    gpu_resource: 'nvidia.com/gpu',
    gpu_count: 1,
    replicas: 1,
    namespace: 'inference',
    cpu_request: '2',
    cpu_limit: '8',
    memory_request: '20Gi',
    memory_limit: '24Gi',
    storage_size: '50Gi',
    vllm_image: 'vllm/vllm-openai:latest',
    inference_runtime: 'vllm',
    context_window: 8192,
    extra_args: '',
    container_port: 8000,
    service_port: 8000,
    health_path: '/health',
    liveness_initial_delay_seconds: 1800,
    liveness_period_seconds: 30,
    liveness_failure_threshold: 3,
    readiness_initial_delay_seconds: 30,
    readiness_period_seconds: 10,
    readiness_failure_threshold: 3,
    shm_size_limit: '4Gi',
    inject_max_model_len: false,
    inject_llama_context: false,
    inject_llama_n_gpu_layers: false,
    n_gpu_layers: 35,
    inject_gpu_memory_utilization: true,
    gpu_memory_utilization: '0.95',
    hf_repo_id: '',
    model_pvc_name: '',
  })
  const [discoveredModels, setDiscoveredModels] = useState<
    DiscoveredModelFile[]
  >([])
  const [discoveredPvcs, setDiscoveredPvcs] = useState<DiscoveredPvc[]>([])
  const [modelsLoading, setModelsLoading] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [showLocalHowTo, setShowLocalHowTo] = useState(false)
  const [deploying, setDeploying] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [nodeSourceData, setNodeSourceData] = useState<NodeSourceData>({
    gpu_nodes: [],
    all_nodes: [],
    no_gpu_fallback: false,
  })
  const [gpuOperatorStatus, setGpuOperatorStatus] =
    useState<GpuOperatorStatusInfo | null>(null)
  const [clusterResources, setClusterResources] =
    useState<GpuResourcesResponse | null>(null)
  const [useCustomResource, setUseCustomResource] = useState(false)
  const [prefillDismissed, setPrefillDismissed] = useState(false)
  const [showVllmFlagsHelp, setShowVllmFlagsHelp] = useState(false)
  const [vllmFlagSearch, setVllmFlagSearch] = useState('')

  /** llama.cpp and whisper both take a plain typed path/id, skipping the discovered-PVC picker. */
  const usesFreeformModelPath =
    formData.inference_runtime === 'llama_cpp' ||
    formData.inference_runtime === 'whisper'

  /** Indexed file rows, or synthetic /models/hf/<slug> rows from PVCs when index is empty (fast API path). */
  const remoteModelPickOptions = useMemo<RemoteModelOption[]>(() => {
    const llama = formData.inference_runtime === 'llama_cpp'
    const whisper = formData.inference_runtime === 'whisper'
    if (whisper) {
      return []
    }
    const indexed = llama
      ? discoveredModels.filter((x) => (x.path || '').endsWith('.gguf'))
      : discoveredModels
    if (indexed.length > 0) {
      return indexed.map((x) => ({ ...x, _source: 'index' }))
    }
    if (llama) {
      return []
    }
    return (discoveredPvcs || [])
      .map((p): RemoteModelOption | null => {
        const slug =
          p.hf_slug ||
          (p.name && String(p.name).startsWith('weaverai-hf-')
            ? String(p.name).slice('weaverai-hf-'.length)
            : '')
        if (!slug) return null
        return {
          path: `/models/hf/${slug}`,
          name: slug,
          kind: 'repo_root',
          repo_id: p.repo_id || '',
          pvc_name: p.name || '',
          hf_slug: slug,
          _source: 'pvc',
        }
      })
      .filter((x): x is RemoteModelOption => x !== null)
  }, [discoveredModels, discoveredPvcs, formData.inference_runtime])

  const filteredVllmFlags = useMemo(() => {
    const q = vllmFlagSearch.trim().toLowerCase()
    if (!q) return vllmModelConfigFlags
    return vllmModelConfigFlags.filter((flag) => {
      const haystack = [
        flag.name,
        ...(flag.aliases || []),
        flag.description || '',
        flag.defaultValue || '',
      ]
        .join(' ')
        .toLowerCase()
      return haystack.includes(q)
    })
  }, [vllmFlagSearch])

  useEffect(() => {
    getGpuOperatorStatus()
      .then(setGpuOperatorStatus)
      .catch(() => setGpuOperatorStatus(null))

    getGpuResources()
      .then((data) => {
        setClusterResources(data)
        if (data.available && data.resources.length > 0) {
          setFormData((prev) => ({
            ...prev,
            gpu_resource: data.resources[0].resource,
          }))
        }
      })
      .catch(() => setClusterResources(null))

    getGatewayComponentStatus('litellm')
      .then((status) => {
        const installed = (status?.status || '').toLowerCase() === 'installed'
        setFormData((prev) => ({ ...prev, add_to_gateway: installed }))
      })
      .catch(() => {
        setFormData((prev) => ({ ...prev, add_to_gateway: false }))
      })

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
        setFormData((prev) => ({
          ...prev,
          target_node: prev.target_node || defaultNode,
        }))
      })
      .catch(() => {
        setNodeSourceData({
          gpu_nodes: [],
          all_nodes: [],
          no_gpu_fallback: true,
        })
      })
  }, [])

  useEffect(() => {
    if (formData.model_source !== 'remote') {
      setDiscoveredModels([])
      return
    }
    let cancelled = false
    setModelsLoading(true)
    getHuggingFaceModels(formData.namespace, false)
      .then((data) => {
        if (!cancelled) {
          setDiscoveredModels(data.items || [])
          setDiscoveredPvcs(data.pvcs || [])
        }
      })
      .catch(() => {
        if (!cancelled) {
          setDiscoveredModels([])
          setDiscoveredPvcs([])
        }
      })
      .finally(() => {
        if (!cancelled) setModelsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [formData.model_source, formData.namespace])

  const handleChange = (
    e: React.ChangeEvent<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >,
  ) => {
    const { name, value, type } = e.target
    setFormData((prev) => {
      if (name === 'inference_runtime') {
        const next = {
          ...prev,
          inference_runtime: value,
        }
        if (value === 'llama_cpp') {
          next.vllm_image = 'ghcr.io/ggml-org/llama.cpp:full-cuda'
        } else if (value === 'whisper') {
          // Left blank so the backend picks :latest-cuda/:latest-cpu based on gpu_count.
          next.vllm_image = ''
        } else {
          next.vllm_image = 'vllm/vllm-openai:latest'
        }
        return next
      }
      return {
        ...prev,
        [name]:
          type === 'number'
            ? parseInt(value, 10) || 0
            : type === 'checkbox'
              ? (e.target as HTMLInputElement).checked
              : value,
      }
    })
  }

  const clampContextWindow = (value: number) => {
    if (Number.isNaN(value)) return 131072
    return Math.min(131072, Math.max(4096, value))
  }

  const handleContextWindowChange = (
    e: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const nextValue = clampContextWindow(parseInt(e.target.value, 10))
    setFormData((prev) => ({ ...prev, context_window: nextValue }))
  }

  const handleModelNameChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const modelName = e.target.value
    setFormData((prev) => {
      const autoName =
        modelName
          .split('/')
          .pop()
          ?.toLowerCase()
          .replace(/[^a-z0-9-]/g, '-')
          .replace(/-+/g, '-')
          .replace(/^-|-$/g, '') || ''
      return {
        ...prev,
        model_name: modelName,
        name:
          prev.name === '' || prev.name === autoGenerateName(prev.model_name)
            ? autoName
            : prev.name,
      }
    })
  }

  const autoGenerateName = (modelName: string) => {
    return (
      modelName
        .split('/')
        .pop()
        ?.toLowerCase()
        .replace(/[^a-z0-9-]/g, '-')
        .replace(/-+/g, '-')
        .replace(/^-|-$/g, '') || ''
    )
  }

  useEffect(() => {
    if (
      initialPrefill?.model_source === 'local' &&
      initialPrefill?.local_model_path
    ) {
      setPrefillDismissed(false)
      setFormData((prev) => ({
        ...prev,
        model_source: 'local',
        target_node: initialPrefill.target_node || prev.target_node,
        local_model_path: initialPrefill.local_model_path || '',
      }))
      return
    }
    const modelName = initialPrefill?.model_name
    if (!modelName) return
    const hfRepoId = initialPrefill?.hf_repo_id || ''
    const modelPvcName = initialPrefill?.model_pvc_name || ''
    setPrefillDismissed(false)
    setFormData((prev) => {
      const suggested = autoGenerateName(modelName)
      const keepName =
        prev.name && prev.name !== autoGenerateName(prev.model_name)
      return {
        ...prev,
        model_source: 'remote',
        model_name: modelName,
        hf_repo_id: hfRepoId,
        model_pvc_name: modelPvcName,
        name: keepName ? prev.name : suggested,
      }
    })
  }, [initialPrefill])

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    setError(null)
    setDeploying(true)

    try {
      const payload: Record<string, unknown> = { ...formData }
      const generatedArgs: string[] = []
      if (formData.inference_runtime === 'vllm') {
        if (
          formData.inject_gpu_memory_utilization &&
          formData.gpu_memory_utilization
        ) {
          generatedArgs.push(
            `--gpu-memory-utilization ${formData.gpu_memory_utilization}`,
          )
        }
        if (!formData.inject_max_model_len) {
          payload.context_window = 0
        }
      }
      const userExtraArgs = (formData.extra_args || '').trim()
      const mergedArgs = [generatedArgs.join(' '), userExtraArgs]
        .filter(Boolean)
        .join(' ')
        .trim()
      payload.extra_args = mergedArgs

      if (
        formData.model_source === 'local' &&
        formData.inference_runtime !== 'whisper'
      ) {
        const rel = (formData.model_name || '').trim()
        payload.model_name = rel.startsWith('/') ? rel : `/models/local/${rel}`
      }
      payload.inference_runtime = formData.inference_runtime
      payload.inject_llama_context = formData.inject_llama_context
      payload.inject_llama_n_gpu_layers = formData.inject_llama_n_gpu_layers
      payload.n_gpu_layers = formData.n_gpu_layers
      payload.inject_max_model_len = formData.inject_max_model_len
      if (!payload.request_auth_token) {
        delete payload.request_auth_token
      }
      if (!payload.extra_args) {
        delete payload.extra_args
      }
      delete payload.inject_gpu_memory_utilization
      delete payload.gpu_memory_utilization
      if (payload.model_source !== 'local') {
        delete payload.target_node
        delete payload.local_model_path
        if (!payload.hf_repo_id) delete payload.hf_repo_id
        if (!payload.model_pvc_name) delete payload.model_pvc_name
      } else {
        delete payload.hf_repo_id
        delete payload.model_pvc_name
      }
      if (payload.inference_runtime !== 'llama_cpp') {
        delete payload.inject_llama_context
        delete payload.inject_llama_n_gpu_layers
        delete payload.n_gpu_layers
      }
      if (payload.inference_runtime !== 'vllm') {
        delete payload.inject_max_model_len
      }
      const result = await deployInferenceModel(payload)

      if (onSuccess) {
        onSuccess(result)
      }
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to deploy model'))
    } finally {
      setDeploying(false)
    }
  }

  const resourcesQueried = clusterResources !== null
  const hasClusterGpus =
    clusterResources?.available && clusterResources.resources.length > 0
  const selectedClusterResource = hasClusterGpus
    ? clusterResources.resources.find(
        (r) => r.resource === formData.gpu_resource,
      )
    : null
  const gpuCountMax = selectedClusterResource
    ? selectedClusterResource.allocatable
    : 8

  const activeRemotePrefill =
    Boolean(initialPrefill?.model_name) &&
    !prefillDismissed &&
    formData.model_source === 'remote' &&
    formData.inference_runtime !== 'whisper'
  const showRemoteModelPathField = !activeRemotePrefill || usesFreeformModelPath

  return (
    <div className={embedded ? 'deploy-page-shell' : 'modal-overlay'}>
      <div
        className={`modal-content deploy-modal ${embedded ? 'deploy-page-modal' : ''}`}
      >
        <div className="modal-header">
          <h2>Deploy inference model</h2>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {onBack && (
              <button
                className="btn btn-secondary"
                type="button"
                onClick={onBack}
                disabled={deploying}
              >
                Back
              </button>
            )}
            {!embedded && (
              <button
                className="modal-close"
                onClick={onClose}
                disabled={deploying}
              >
                &times;
              </button>
            )}
          </div>
        </div>
        <form onSubmit={handleSubmit}>
          <div className="modal-body deploy-modal-body">
            {error && <div className="deploy-error">{error}</div>}

            <div className="form-section">
              <h3 className="form-section-title">Basic Settings</h3>

              <div className="form-group">
                <label htmlFor="model_source">Model Source</label>
                <select
                  id="model_source"
                  name="model_source"
                  value={formData.model_source}
                  onChange={handleChange}
                >
                  <option value="remote">
                    Cluster storage (per-model PVC)
                  </option>
                  <option value="local">
                    Local host path on node (air-gapped)
                  </option>
                </select>
              </div>

              <div className="form-group">
                <label htmlFor="inference_runtime">Runtime</label>
                <select
                  id="inference_runtime"
                  name="inference_runtime"
                  value={formData.inference_runtime}
                  onChange={handleChange}
                >
                  <option value="vllm">vLLM</option>
                  <option value="llama_cpp">
                    llama.cpp (llama-server, GGUF path)
                  </option>
                  <option value="whisper">
                    Whisper (speaches, speech-to-text)
                  </option>
                </select>
                <span className="form-hint">
                  {formData.inference_runtime === 'whisper' ? (
                    <>
                      Whisper (via speaches) takes a Hugging Face repo id (e.g.{' '}
                      <code>Systran/faster-whisper-small</code>). With a local
                      host path it must already exist in that exact repo id's HF
                      cache layout on the node (
                      <code>models--org--repo/snapshots/...</code>), or the
                      deploy fails fast instead of silently downloading — this
                      is the air-gapped path. With cluster storage the model is{' '}
                      <strong>not</strong> fetched automatically; install it
                      once via <code>POST /v1/models/&lt;repo id&gt;</code>{' '}
                      after the pod is ready.
                    </>
                  ) : (
                    <>
                      vLLM loads HF-style model directories from{' '}
                      <code>/models/...</code>. llama.cpp requires a{' '}
                      <code>.gguf</code> file path on the shared volume.
                    </>
                  )}
                </span>
              </div>

              {formData.model_source === 'remote' && (
                <>
                  {activeRemotePrefill && (
                    <div className="deploy-prefill-banner">
                      <div className="deploy-prefill-banner-main">
                        <div className="deploy-prefill-title">
                          Selected from downloaded models
                        </div>
                        <div className="deploy-prefill-lines">
                          <span>
                            <strong>Repo</strong>{' '}
                            {initialPrefill?.repo_label ||
                              initialPrefill?.hf_repo_id ||
                              '—'}
                          </span>
                          <span>
                            <strong>PVC</strong>{' '}
                            <code className="deploy-prefill-code">
                              {initialPrefill?.model_pvc_name ||
                                formData.model_pvc_name}
                            </code>
                          </span>
                          <span>
                            <strong>Path</strong>{' '}
                            <code className="deploy-prefill-code">
                              {formData.model_name}
                            </code>
                          </span>
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setPrefillDismissed(true)}
                      >
                        Change model
                      </button>
                    </div>
                  )}
                  {!activeRemotePrefill &&
                    discoveredPvcs.length > 0 &&
                    formData.inference_runtime !== 'whisper' && (
                      <div className="form-group">
                        <label>Model volumes (PVCs)</label>
                        <div
                          className="form-hint"
                          style={{ marginBottom: '8px' }}
                        >
                          Requested / bound size per downloaded repo
                        </div>
                        <table
                          className="inference-models-table"
                          style={{ width: '100%', fontSize: '13px' }}
                        >
                          <thead>
                            <tr>
                              <th>PVC</th>
                              <th>Repo</th>
                              <th>Phase</th>
                              <th>Request</th>
                              <th>Capacity</th>
                            </tr>
                          </thead>
                          <tbody>
                            {discoveredPvcs.map((p) => (
                              <tr key={p.name}>
                                <td className="inference-model-cell-code">
                                  {p.name}
                                </td>
                                <td>{p.repo_id || '—'}</td>
                                <td>{p.phase || '—'}</td>
                                <td>{p.storage_request || '—'}</td>
                                <td>{p.capacity || '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  {!activeRemotePrefill &&
                    formData.inference_runtime !== 'whisper' && (
                      <div className="form-group">
                        <label htmlFor="discovered_pick">
                          Choose model path (optional)
                        </label>
                        <div
                          style={{
                            display: 'flex',
                            gap: '8px',
                            flexWrap: 'wrap',
                            alignItems: 'center',
                          }}
                        >
                          <select
                            id="discovered_pick"
                            value=""
                            onChange={(e) => {
                              const v = e.target.value
                              if (!v) return
                              const item = remoteModelPickOptions.find(
                                (x) => x.path === v,
                              )
                              setFormData((prev) => ({
                                ...prev,
                                model_name: v,
                                hf_repo_id: item?.repo_id || prev.hf_repo_id,
                                model_pvc_name:
                                  item?.pvc_name || prev.model_pvc_name,
                              }))
                            }}
                          >
                            <option value="">
                              {remoteModelPickOptions.length === 0 &&
                              formData.inference_runtime === 'llama_cpp'
                                ? '— No .gguf in index — type path or Refresh index —'
                                : '— Select model directory or file —'}
                            </option>
                            {remoteModelPickOptions.map((x) => (
                              <option key={x.path} value={x.path}>
                                {x.path}
                                {x.pvc_name ? `  [${x.pvc_name}]` : ''}
                                {x._source === 'pvc' ? '  (from volume)' : ''}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => {
                              setModelsLoading(true)
                              getHuggingFaceModels(formData.namespace, true)
                                .then((d) => {
                                  setDiscoveredModels(d.items || [])
                                  setDiscoveredPvcs(d.pvcs || [])
                                })
                                .catch(() => {
                                  setDiscoveredModels([])
                                  setDiscoveredPvcs([])
                                })
                                .finally(() => setModelsLoading(false))
                            }}
                          >
                            {modelsLoading ? '…' : 'Refresh index'}
                          </button>
                        </div>
                        <span className="form-hint">
                          Lists indexed files after{' '}
                          <strong>Refresh index</strong>, or suggests{' '}
                          <code>/models/hf/…</code> from each bound volume. For
                          llama.cpp, use Refresh index to list{' '}
                          <code>.gguf</code> files or enter the path manually.
                          Download models on the{' '}
                          <a href="/inference/huggingface">HuggingFace</a> page
                          first.
                        </span>
                      </div>
                    )}
                  {showRemoteModelPathField && (
                    <div className="form-group">
                      <label htmlFor="model_name">
                        {formData.inference_runtime === 'whisper'
                          ? 'Hugging Face repo id *'
                          : 'Model path on volume *'}
                      </label>
                      <input
                        type="text"
                        id="model_name"
                        name="model_name"
                        value={formData.model_name}
                        onChange={handleModelNameChange}
                        placeholder={
                          formData.inference_runtime === 'llama_cpp'
                            ? '/models/hf/org--repo/file.gguf'
                            : formData.inference_runtime === 'whisper'
                              ? 'Systran/faster-whisper-small'
                              : '/models/hf/org--repo'
                        }
                        required
                      />
                      <span className="form-hint">
                        {formData.inference_runtime === 'whisper' ? (
                          <>
                            Hugging Face repo id, e.g.{' '}
                            <code>Systran/faster-whisper-large-v3</code>.
                            Current speaches images do <strong>not</strong>{' '}
                            download on first request: after the pod is ready,
                            install the model once with{' '}
                            <code>POST /v1/models/&lt;repo id&gt;</code> against
                            the deployment (needs internet), or use a local host
                            path with a pre-populated cache for air-gapped
                            clusters.
                          </>
                        ) : (
                          <>
                            Absolute path inside the container (under{' '}
                            <code>/models</code>). For vLLM this is usually the
                            snapshot directory; for llama.cpp a single{' '}
                            <code>.gguf</code> file.
                            {activeRemotePrefill &&
                              formData.inference_runtime === 'llama_cpp' && (
                                <>
                                  {' '}
                                  For llama.cpp, append the <code>
                                    .gguf
                                  </code>{' '}
                                  filename if needed.
                                </>
                              )}
                          </>
                        )}
                      </span>
                    </div>
                  )}
                </>
              )}

              {formData.model_source === 'local' && (
                <div className="local-model-section">
                  {nodeSourceData.no_gpu_fallback && (
                    <div className="local-node-warning">
                      No GPU nodes detected. You can still choose any node
                      manually; ensure model files and runtime requirements are
                      available on that node.
                    </div>
                  )}
                  <div className="form-group">
                    <label htmlFor="target_node">Target Node *</label>
                    <select
                      id="target_node"
                      name="target_node"
                      value={formData.target_node}
                      onChange={handleChange}
                      required={formData.model_source === 'local'}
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
                  <div className="form-group">
                    <label htmlFor="local_model_path">
                      {formData.inference_runtime === 'whisper'
                        ? 'Host Path to HF Cache Folder *'
                        : 'Host Path to Model Folder *'}
                    </label>
                    <input
                      type="text"
                      id="local_model_path"
                      name="local_model_path"
                      value={formData.local_model_path}
                      onChange={handleChange}
                      placeholder={
                        formData.inference_runtime === 'whisper'
                          ? '/home/weaver/whisper-models'
                          : '/mnt/models/llama3'
                      }
                      required={formData.model_source === 'local'}
                    />
                    <span className="form-hint">
                      {formData.inference_runtime === 'whisper'
                        ? 'Absolute host path on selected node, containing the models--org--repo cache dir(s)'
                        : 'Absolute host path on selected node'}
                    </span>
                  </div>
                  <div className="form-group">
                    <label htmlFor="local_model_name">
                      {formData.inference_runtime === 'whisper'
                        ? 'Hugging Face Repo Id *'
                        : 'Model file relative to host folder *'}
                    </label>
                    <input
                      type="text"
                      id="local_model_name"
                      name="model_name"
                      value={formData.model_name}
                      onChange={handleChange}
                      placeholder={
                        formData.inference_runtime === 'whisper'
                          ? 'e.g. Systran/faster-whisper-large-v3'
                          : 'e.g. weights/model.gguf'
                      }
                      required={formData.model_source === 'local'}
                    />
                    <span className="form-hint">
                      {formData.inference_runtime === 'whisper'
                        ? 'Must exactly match the repo id already cached at models--org--repo under the host path above'
                        : 'Mounted at /models/local/… inside the container'}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary local-howto-btn"
                    onClick={() => setShowLocalHowTo(true)}
                  >
                    How to use local node path
                  </button>
                </div>
              )}

              <div className="form-group">
                <label htmlFor="name">Deployment Name *</label>
                <input
                  type="text"
                  id="name"
                  name="name"
                  value={formData.name}
                  onChange={handleChange}
                  placeholder={
                    formData.model_source === 'remote'
                      ? 'Auto-generated from model name'
                      : 'e.g. llama3-local'
                  }
                  required
                  pattern="[a-z0-9][a-z0-9-]*[a-z0-9]"
                  title="Lowercase letters, numbers, and hyphens only"
                />
                <span className="form-hint">
                  Used as Kubernetes resource name
                </span>
              </div>

              <div className="form-group">
                <label htmlFor="request_auth_token">
                  Model Request Auth Token
                </label>
                <input
                  type="password"
                  id="request_auth_token"
                  name="request_auth_token"
                  value={formData.request_auth_token}
                  onChange={handleChange}
                  placeholder="Optional - token required for requests to this model"
                />
                <span className="form-hint">
                  Used for direct model auth and gateway model calls
                </span>
              </div>

              <div className="form-group">
                <label className="gpu-custom-toggle" htmlFor="add_to_gateway">
                  <input
                    type="checkbox"
                    id="add_to_gateway"
                    name="add_to_gateway"
                    checked={!!formData.add_to_gateway}
                    onChange={(e) => {
                      const checked = e.target.checked
                      setFormData((prev) => ({
                        ...prev,
                        add_to_gateway: checked,
                      }))
                    }}
                  />
                  Add to gateway after deploy
                </label>
                <span className="form-hint">
                  Auto-enabled when LiteLLM is installed; you can change it
                  before deploy.
                </span>
              </div>

              {gpuOperatorStatus && !gpuOperatorStatus.installed && (
                <div className="gpu-operator-warning">
                  NVIDIA GPU Operator is not installed on the cluster. GPU
                  resources will not be available.{' '}
                  <a
                    href="/inference/gpu-operator"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Install GPU Operator
                  </a>
                </div>
              )}
              {gpuOperatorStatus && gpuOperatorStatus.installed && (
                <div
                  className={`gpu-operator-ok ${gpuOperatorStatus.status === 'yellow' ? 'gpu-operator-degraded' : ''}`}
                >
                  GPU Operator:{' '}
                  {gpuOperatorStatus.status === 'green'
                    ? 'Installed'
                    : 'Degraded'}{' '}
                  &mdash; {gpuOperatorStatus.message}
                </div>
              )}

              <div className="form-group">
                <div className="gpu-resource-header">
                  <label htmlFor="gpu_resource">GPU Resource</label>
                  <label className="gpu-custom-toggle">
                    <input
                      type="checkbox"
                      checked={useCustomResource}
                      onChange={(e) => {
                        setUseCustomResource(e.target.checked)
                        if (!e.target.checked) {
                          setFormData((prev) => ({
                            ...prev,
                            gpu_resource: hasClusterGpus
                              ? clusterResources.resources[0].resource
                              : 'nvidia.com/gpu',
                          }))
                        }
                      }}
                    />
                    Custom
                  </label>
                </div>

                {useCustomResource ? (
                  <input
                    type="text"
                    id="gpu_resource"
                    name="gpu_resource"
                    value={formData.gpu_resource}
                    onChange={handleChange}
                    placeholder="e.g. nvidia.com/gpu"
                  />
                ) : (
                  <select
                    id="gpu_resource"
                    name="gpu_resource"
                    value={formData.gpu_resource}
                    onChange={handleChange}
                  >
                    {hasClusterGpus ? (
                      <optgroup label="Available on Cluster">
                        {clusterResources.resources.map((r) => (
                          <option key={r.resource} value={r.resource}>
                            {formatResourceLabel(r.resource)} — {r.allocatable}{' '}
                            available
                          </option>
                        ))}
                      </optgroup>
                    ) : resourcesQueried && !hasClusterGpus ? (
                      <optgroup label="No GPU resources detected on cluster">
                        {DEFAULT_GPU_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </optgroup>
                    ) : (
                      <optgroup label="Default">
                        {DEFAULT_GPU_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                )}
                <span className="form-hint">
                  {hasClusterGpus && !useCustomResource
                    ? 'Detected from cluster nodes'
                    : useCustomResource
                      ? 'Enter a Kubernetes GPU resource name'
                      : resourcesQueried
                        ? 'No GPU resources detected on cluster nodes — use Custom for manual entry'
                        : 'Kubernetes GPU resource name'}
                </span>
              </div>

              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="gpu_count">GPU Resource Count</label>
                  <input
                    type="number"
                    id="gpu_count"
                    name="gpu_count"
                    value={formData.gpu_count}
                    onChange={handleChange}
                    min="1"
                    max={gpuCountMax}
                  />
                  <span className="form-hint">
                    {selectedClusterResource
                      ? `Max ${selectedClusterResource.allocatable} available on cluster`
                      : 'How many of the selected GPU resource'}
                  </span>
                </div>
                <div className="form-group">
                  <label htmlFor="replicas">Replicas</label>
                  <input
                    type="number"
                    id="replicas"
                    name="replicas"
                    value={formData.replicas}
                    onChange={handleChange}
                    min="1"
                    max="16"
                  />
                </div>
              </div>
            </div>

            <div className="form-section">
              <button
                type="button"
                className="advanced-toggle"
                onClick={() => setShowAdvanced(!showAdvanced)}
              >
                {showAdvanced ? '▼' : '▶'} Advanced Settings
              </button>

              {showAdvanced && (
                <div className="advanced-settings">
                  <div className="form-group">
                    <label htmlFor="namespace">Namespace</label>
                    <input
                      type="text"
                      id="namespace"
                      name="namespace"
                      value={formData.namespace}
                      onChange={handleChange}
                    />
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="cpu_request">CPU Request</label>
                      <input
                        type="text"
                        id="cpu_request"
                        name="cpu_request"
                        value={formData.cpu_request}
                        onChange={handleChange}
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="cpu_limit">CPU Limit</label>
                      <input
                        type="text"
                        id="cpu_limit"
                        name="cpu_limit"
                        value={formData.cpu_limit}
                        onChange={handleChange}
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="memory_request">Memory Request</label>
                      <input
                        type="text"
                        id="memory_request"
                        name="memory_request"
                        value={formData.memory_request}
                        onChange={handleChange}
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="memory_limit">Memory Limit</label>
                      <input
                        type="text"
                        id="memory_limit"
                        name="memory_limit"
                        value={formData.memory_limit}
                        onChange={handleChange}
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="storage_size">Storage Size</label>
                      <input
                        type="text"
                        id="storage_size"
                        name="storage_size"
                        value={formData.storage_size}
                        onChange={handleChange}
                      />
                      <span className="form-hint">
                        Legacy; per-repo PVC size is set at download time on the
                        HuggingFace page
                      </span>
                    </div>
                    <div className="form-group">
                      <label htmlFor="vllm_image">Container image</label>
                      <input
                        type="text"
                        id="vllm_image"
                        name="vllm_image"
                        value={formData.vllm_image}
                        onChange={handleChange}
                      />
                    </div>
                  </div>

                  <div className="form-hint" style={{ marginBottom: '12px' }}>
                    Probes preset: /health on port 8000, readiness starts at 30s
                    (10s period), liveness starts at 1800s (30s period).
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="container_port">Container Port</label>
                      <input
                        type="number"
                        id="container_port"
                        name="container_port"
                        value={formData.container_port}
                        onChange={handleChange}
                        min="1"
                        max="65535"
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="service_port">Service Port</label>
                      <input
                        type="number"
                        id="service_port"
                        name="service_port"
                        value={formData.service_port}
                        onChange={handleChange}
                        min="1"
                        max="65535"
                      />
                    </div>
                  </div>

                  <div className="form-group">
                    <label htmlFor="health_path">Health Probe Path</label>
                    <input
                      type="text"
                      id="health_path"
                      name="health_path"
                      value={formData.health_path}
                      onChange={handleChange}
                      placeholder="/health"
                    />
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="liveness_initial_delay_seconds">
                        Liveness Initial Delay (s)
                      </label>
                      <input
                        type="number"
                        id="liveness_initial_delay_seconds"
                        name="liveness_initial_delay_seconds"
                        value={formData.liveness_initial_delay_seconds}
                        onChange={handleChange}
                        min="0"
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="liveness_period_seconds">
                        Liveness Period (s)
                      </label>
                      <input
                        type="number"
                        id="liveness_period_seconds"
                        name="liveness_period_seconds"
                        value={formData.liveness_period_seconds}
                        onChange={handleChange}
                        min="1"
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="liveness_failure_threshold">
                        Liveness Failure Threshold
                      </label>
                      <input
                        type="number"
                        id="liveness_failure_threshold"
                        name="liveness_failure_threshold"
                        value={formData.liveness_failure_threshold}
                        onChange={handleChange}
                        min="1"
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="readiness_initial_delay_seconds">
                        Readiness Initial Delay (s)
                      </label>
                      <input
                        type="number"
                        id="readiness_initial_delay_seconds"
                        name="readiness_initial_delay_seconds"
                        value={formData.readiness_initial_delay_seconds}
                        onChange={handleChange}
                        min="0"
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="readiness_period_seconds">
                        Readiness Period (s)
                      </label>
                      <input
                        type="number"
                        id="readiness_period_seconds"
                        name="readiness_period_seconds"
                        value={formData.readiness_period_seconds}
                        onChange={handleChange}
                        min="1"
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="readiness_failure_threshold">
                        Readiness Failure Threshold
                      </label>
                      <input
                        type="number"
                        id="readiness_failure_threshold"
                        name="readiness_failure_threshold"
                        value={formData.readiness_failure_threshold}
                        onChange={handleChange}
                        min="1"
                      />
                    </div>
                  </div>

                  <div className="form-group">
                    <label htmlFor="shm_size_limit">/dev/shm Size Limit</label>
                    <input
                      type="text"
                      id="shm_size_limit"
                      name="shm_size_limit"
                      value={formData.shm_size_limit}
                      onChange={handleChange}
                      placeholder="4Gi"
                    />
                    <span className="form-hint">
                      Maps to emptyDir memory sizeLimit for /dev/shm
                    </span>
                  </div>

                  {formData.inference_runtime === 'vllm' && (
                    <div className="form-group">
                      <label htmlFor="context_window">Context Window</label>
                      <label
                        className="gpu-custom-toggle"
                        htmlFor="inject_max_model_len"
                      >
                        <input
                          type="checkbox"
                          id="inject_max_model_len"
                          name="inject_max_model_len"
                          checked={!!formData.inject_max_model_len}
                          onChange={handleChange}
                        />
                        Inject as --max-model-len
                      </label>
                      <div className="context-window-controls">
                        <input
                          type="range"
                          id="context_window"
                          name="context_window"
                          min="4096"
                          max="131072"
                          step="512"
                          value={formData.context_window}
                          onChange={handleContextWindowChange}
                          disabled={!formData.inject_max_model_len}
                        />
                        <input
                          type="number"
                          min="4096"
                          max="131072"
                          step="512"
                          value={formData.context_window}
                          onChange={handleContextWindowChange}
                          disabled={!formData.inject_max_model_len}
                        />
                      </div>
                      <span className="form-hint">
                        Pass --max-model-len when enabled
                      </span>
                    </div>
                  )}

                  {formData.inference_runtime === 'llama_cpp' && (
                    <div className="form-section">
                      <h3 className="form-section-title">llama.cpp options</h3>
                      <div className="form-group">
                        <label
                          className="gpu-custom-toggle"
                          htmlFor="inject_llama_context"
                        >
                          <input
                            type="checkbox"
                            id="inject_llama_context"
                            name="inject_llama_context"
                            checked={!!formData.inject_llama_context}
                            onChange={handleChange}
                          />
                          Pass <code>-c</code> / context size
                        </label>
                        <input
                          type="number"
                          name="context_window"
                          min="256"
                          max="131072"
                          value={formData.context_window}
                          onChange={handleChange}
                          disabled={!formData.inject_llama_context}
                        />
                      </div>
                      <div className="form-group">
                        <label
                          className="gpu-custom-toggle"
                          htmlFor="inject_llama_n_gpu_layers"
                        >
                          <input
                            type="checkbox"
                            id="inject_llama_n_gpu_layers"
                            name="inject_llama_n_gpu_layers"
                            checked={!!formData.inject_llama_n_gpu_layers}
                            onChange={handleChange}
                          />
                          Pass <code>--n-gpu-layers</code>
                        </label>
                        <input
                          type="number"
                          name="n_gpu_layers"
                          min="0"
                          max="200"
                          value={formData.n_gpu_layers}
                          onChange={handleChange}
                          disabled={!formData.inject_llama_n_gpu_layers}
                        />
                      </div>
                    </div>
                  )}

                  {formData.inference_runtime === 'vllm' && (
                    <div className="form-section">
                      <div className="vllm-flags-header">
                        <h3 className="form-section-title">vLLM Flags</h3>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setShowVllmFlagsHelp(true)}
                        >
                          Help
                        </button>
                      </div>

                      <div className="form-row">
                        <div className="form-group">
                          <label
                            className="gpu-custom-toggle"
                            htmlFor="inject_gpu_memory_utilization"
                          >
                            <input
                              type="checkbox"
                              id="inject_gpu_memory_utilization"
                              name="inject_gpu_memory_utilization"
                              checked={!!formData.inject_gpu_memory_utilization}
                              onChange={handleChange}
                            />
                            Inject --gpu-memory-utilization
                          </label>
                          <input
                            type="text"
                            name="gpu_memory_utilization"
                            value={formData.gpu_memory_utilization}
                            onChange={handleChange}
                            placeholder="0.95"
                            disabled={!formData.inject_gpu_memory_utilization}
                          />
                          <span className="form-hint">
                            Default is 0.95; change if needed.
                          </span>
                        </div>
                      </div>

                      <div className="form-group">
                        <label htmlFor="extra_args">vLLM Flags</label>
                        <textarea
                          id="extra_args"
                          name="extra_args"
                          value={formData.extra_args}
                          onChange={handleChange}
                          rows={4}
                          placeholder="Example: --dtype bfloat16 --max-num-seqs 64 --tensor-parallel-size 2"
                        />
                        <span className="form-hint">
                          Free text flags appended to <code>vllm serve</code>.
                          Use Help for offline ModelConfig flag docs.
                        </span>
                      </div>
                    </div>
                  )}

                  {formData.inference_runtime !== 'vllm' &&
                    formData.inference_runtime !== 'whisper' && (
                      <div className="form-group">
                        <label htmlFor="extra_args">
                          Extra CLI (
                          {formData.inference_runtime === 'llama_cpp'
                            ? 'llama-server'
                            : 'vllm serve'}
                          )
                        </label>
                        <input
                          type="text"
                          id="extra_args"
                          name="extra_args"
                          value={formData.extra_args}
                          onChange={handleChange}
                          placeholder="Any additional custom flags not covered above"
                        />
                        <span className="form-hint">
                          Appended to the server command for the selected
                          runtime
                        </span>
                      </div>
                    )}
                </div>
              )}
            </div>
          </div>

          <div className="modal-footer">
            {onClose && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={onClose}
                disabled={deploying}
              >
                Cancel
              </button>
            )}
            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                deploying ||
                !formData.name ||
                (formData.model_source === 'remote'
                  ? !formData.model_name
                  : !formData.target_node ||
                    !formData.local_model_path ||
                    !formData.model_name) ||
                (formData.model_source === 'remote' &&
                  formData.inference_runtime === 'llama_cpp' &&
                  !!formData.model_name &&
                  !formData.model_name.endsWith('.gguf'))
              }
            >
              {deploying ? 'Deploying...' : 'Deploy Model'}
            </button>
          </div>
        </form>
      </div>
      {showLocalHowTo && (
        <div className="modal-overlay">
          <div className="modal-content local-howto-modal">
            <div className="modal-header">
              <h2>Local Node Path - How to</h2>
              <button
                className="modal-close"
                onClick={() => setShowLocalHowTo(false)}
              >
                &times;
              </button>
            </div>
            <div className="modal-body">
              {formData.inference_runtime === 'whisper' ? (
                <>
                  <ol className="local-howto-list">
                    <li>
                      On a machine with internet access, download the repo into
                      a fresh cache dir:{' '}
                      <code>
                        huggingface-cli download &lt;org/repo&gt; --cache-dir
                        ./hf-cache
                      </code>
                      . This produces{' '}
                      <code>
                        hf-cache/models--&lt;org&gt;--&lt;repo&gt;/snapshots/…
                      </code>
                      .
                    </li>
                    <li>
                      Copy the whole <code>hf-cache</code> folder (not just the{' '}
                      <code>models--org--repo</code> subdir) onto the air-gapped
                      node's filesystem.
                    </li>
                    <li>
                      Choose that node as <strong>Target Node</strong> above.
                    </li>
                    <li>
                      Point <strong>Host Path to HF Cache Folder</strong> at the{' '}
                      <code>hf-cache</code> folder itself — its parent, not the{' '}
                      <code>models--org--repo</code> dir.
                    </li>
                    <li>
                      Set <strong>Hugging Face Repo Id</strong> to the exact{' '}
                      <code>org/repo</code> string used in the download command
                      — it must match the <code>models--org--repo</code> subdir
                      name.
                    </li>
                    <li>
                      Deployment preflights that the{' '}
                      <code>models--org--repo</code> subdir exists under the
                      host path before creating workload resources, then mounts
                      the host path read-only at{' '}
                      <code>~/.cache/huggingface/hub</code> with{' '}
                      <code>HF_HUB_OFFLINE=1</code>.
                    </li>
                  </ol>
                  <p className="form-hint">
                    Tip: re-run the same <code>huggingface-cli download</code>{' '}
                    command to update/verify a cache — it's idempotent and
                    resumable.
                  </p>
                </>
              ) : (
                <>
                  <ol className="local-howto-list">
                    <li>
                      Copy model files into the air-gapped cluster node
                      filesystem first.
                    </li>
                    <li>
                      Choose a target node in this form (GPU nodes are preferred
                      automatically).
                    </li>
                    <li>
                      Point <strong>Host Path to Model Folder</strong> at the
                      absolute host path containing the model file(s) on that
                      node.
                    </li>
                    <li>
                      Set <strong>Model file relative to host folder</strong> to
                      the file's path relative to that folder (e.g.{' '}
                      <code>weights/model.gguf</code>).
                    </li>
                    <li>
                      Deployment validates the path before creating workload
                      resources, then mounts it read-only at{' '}
                      <code>/models/local/…</code> inside the container.
                    </li>
                  </ol>
                  <p className="form-hint">
                    Tip: ensure the selected node has GPU/runtime prerequisites
                    and read access to the path.
                  </p>
                </>
              )}
            </div>
            <div className="modal-footer">
              <button
                className="btn btn-primary"
                type="button"
                onClick={() => setShowLocalHowTo(false)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
      {showVllmFlagsHelp && (
        <div className="modal-overlay">
          <div className="modal-content vllm-help-modal">
            <div className="modal-header">
              <h2>vLLM ModelConfig Flags (Offline)</h2>
              <button
                className="modal-close"
                onClick={() => setShowVllmFlagsHelp(false)}
              >
                &times;
              </button>
            </div>
            <div className="modal-body">
              <div className="form-group" style={{ marginBottom: '10px' }}>
                <label htmlFor="vllm-flag-search">Search flags</label>
                <input
                  id="vllm-flag-search"
                  type="text"
                  value={vllmFlagSearch}
                  onChange={(e) => setVllmFlagSearch(e.target.value)}
                  placeholder="Search by flag name, alias, or description"
                />
                <span className="form-hint">
                  Source: vLLM docs ModelConfig section, stored offline for
                  quick reference.
                </span>
              </div>
              <div className="vllm-flags-list">
                {filteredVllmFlags.map((flag) => (
                  <details key={flag.name} className="vllm-flag-item">
                    <summary>
                      <code>{flag.name}</code>
                      {(flag.aliases?.length ?? 0) > 0 && (
                        <span> ({flag.aliases?.join(', ')})</span>
                      )}
                    </summary>
                    <p>{flag.description}</p>
                    {flag.defaultValue && (
                      <p>
                        <strong>Default:</strong>{' '}
                        <code>{flag.defaultValue}</code>
                      </p>
                    )}
                    {flag.choices && (
                      <p>
                        <strong>Choices:</strong> {flag.choices.join(', ')}
                      </p>
                    )}
                  </details>
                ))}
                {filteredVllmFlags.length === 0 && (
                  <p className="form-hint">No flags matched your search.</p>
                )}
              </div>
            </div>
            <div className="modal-footer">
              <button
                className="btn btn-primary"
                type="button"
                onClick={() => setShowVllmFlagsHelp(false)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default DeployModelModal
