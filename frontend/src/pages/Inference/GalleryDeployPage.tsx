import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import {
  deployInferenceModel,
  getDeploymentProfiles,
  getGpuDevices,
  getModelGalleryVllmImage,
  getSuggestedExternalHostname,
} from '../../services/api'
import type {
  DeploymentProfileItem,
  GalleryDeployConfig,
  GpuDevice,
  InferenceDeploymentConfig,
} from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import CopyButton from '@/components/CopyButton/CopyButton'
import { validateGalleryK8sName, GALLERY_NAME_HINT } from './galleryName'
import '../Cluster/Page.css'
import './Inference.css'

interface GalleryPrefill {
  gallery_model_name?: string
  target_node?: string
  name?: string
  host_path?: string
  /** Model `max_position_embeddings` from the gallery listing. */
  model_context?: number
  weight_bytes?: number
  model_type?: string
}

const ENV_VAR_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/
export const GPU_UTIL_SOFT_CAP = 0.9
export const GPU_VRAM_WARN = 0.8
export const GPU_VRAM_HIGH_RISK = 0.9

export function profileCardDisabled(profile: {
  available: boolean
  gpu_count: number
}): boolean {
  return !profile.available && profile.gpu_count > 0
}

/** 8192 → "8K", 131072 → "128K", 262144 → "256K", 512 → "512". */
export function formatContextTokens(tokens: number | null | undefined): string {
  if (!tokens || tokens <= 0) return '—'
  if (tokens < 1024) return tokens.toLocaleString()
  const k = tokens / 1024
  return `${Number.isInteger(k) ? k : k.toFixed(1)}K`
}

/** "8Gi" → "8 GiB", "512Mi" → "512 MiB"; anything else passes through. */
function formatK8sMemory(value: string): string {
  const m = /^(\d+(?:\.\d+)?)(Gi|Mi|G|M)$/.exec(value.trim())
  if (!m) return value
  const unit = { Gi: 'GiB', Mi: 'MiB', G: 'GB', M: 'MB' }[m[2]] || m[2]
  return `${m[1]} ${unit}`
}

function normalizeProfileGroup(
  group: string | undefined | null,
): 'by-size' | 'by-context' {
  if (group === 'by-context' || group === 'long-context') return 'by-context'
  return 'by-size'
}

const PROFILE_GROUPS: {
  key: 'by-size' | 'by-context'
  title: string
  hint: string
}[] = [
  {
    key: 'by-size',
    title: 'By model size',
    hint: 'VRAM share for everyday chat and embedding. Recommended from weight size.',
  },
  {
    key: 'by-context',
    title: 'By context length',
    hint: 'Extra VRAM for long KV cache. Only when the model native window supports it.',
  },
]

export function projectedGpuUtilization(
  committedUtilization: number,
  profileUtilization?: number | null,
): number {
  return committedUtilization + (profileUtilization || 0)
}

function formatArgsForDisplay(args: string): string {
  return args
    .trim()
    .replace(/\s+(--)/g, '\n$1')
    .replace(/\n+/g, '\n')
    .trim()
}

function parseArgsFromDisplay(text: string): string {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join(' ')
}

function validateEnvVars(text: string): string | null {
  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim()
    if (!line || line.startsWith('#')) continue
    const eq = line.indexOf('=')
    if (eq <= 0) return `Invalid env var line (expected KEY=VALUE): ${line}`
    const key = line.slice(0, eq).trim()
    if (!ENV_VAR_NAME_RE.test(key))
      return `Invalid environment variable name: ${key}`
  }
  return null
}

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`
}

function vramReservationBand(
  projected: number | null,
): 'ok' | 'warn' | 'high' | null {
  if (projected == null) return null
  if (projected > GPU_VRAM_HIGH_RISK) return 'high'
  if (projected >= GPU_VRAM_WARN) return 'warn'
  return 'ok'
}

function formatMib(value: number): string {
  if (value >= 1024) return `${(value / 1024).toFixed(1)} GiB`
  return `${value} MiB`
}

const GalleryDeployPage = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const prefill = ((location.state as { prefill?: GalleryPrefill })?.prefill ||
    {}) as GalleryPrefill

  const [form, setForm] = useState({
    name: prefill.name || prefill.gallery_model_name || '',
    gallery_model_name: prefill.gallery_model_name || '',
    target_node: prefill.target_node || '',
    host_path: prefill.host_path || '',
    cpu_request: '2',
    cpu_limit: '8',
    memory_request: '8Gi',
    memory_limit: '16Gi',
    gpu_resource: 'nvidia.com/gpu',
    gpu_count: 1,
    extra_args: '',
    env_vars: '',
    add_to_gateway: false,
    create_external_access: false,
    external_hostname: '',
    namespace: 'inference',
    deployment_profile: '',
    gpu_pinning_enabled: false,
    gpu_device_index: null as number | null,
    gpu_device_uuid: '',
    cdi_device: '',
    runtime_class_name: 'nvidia',
  })
  const [extraArgsDisplay, setExtraArgsDisplay] = useState('')
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [profiles, setProfiles] = useState<DeploymentProfileItem[]>([])
  const [profilesError, setProfilesError] = useState<string | null>(null)
  const [modelContext, setModelContext] = useState<number | null>(
    prefill.model_context ?? null,
  )
  const [devices, setDevices] = useState<GpuDevice[]>([])
  const [devicesError, setDevicesError] = useState<string | null>(null)
  const [vllmPresent, setVllmPresent] = useState<boolean | null>(null)
  const [vllmImage, setVllmImage] = useState('')
  const [vllmCheckError, setVllmCheckError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const hostnameSuggestionRef = useRef('')
  const confirm = useConfirm()

  const selectedProfile = profiles.find(
    (p) => p.key === form.deployment_profile,
  )
  const selectedGpu =
    devices.find((d) => d.uuid === form.gpu_device_uuid) || null
  const schedulerChoose = !form.gpu_pinning_enabled

  const projectedUtil = useMemo(() => {
    if (!selectedGpu || !selectedProfile) return null
    return projectedGpuUtilization(
      selectedGpu.committed_utilization,
      selectedProfile.gpu_memory_utilization,
    )
  }, [selectedGpu, selectedProfile])
  const vramBand = vramReservationBand(projectedUtil)
  const deployNameError = validateGalleryK8sName(
    form.name || form.gallery_model_name,
    'Deployment name',
  )

  const applyProfile = (profile: DeploymentProfileItem) => {
    setForm((prev) => ({
      ...prev,
      deployment_profile: profile.key,
      cpu_request: profile.cpu_request,
      cpu_limit: profile.cpu_limit,
      memory_request: profile.memory_request,
      memory_limit: profile.memory_limit,
      gpu_count: profile.gpu_count,
      extra_args: profile.extra_args,
      gpu_pinning_enabled:
        profile.gpu_count > 0 ? prev.gpu_pinning_enabled : false,
    }))
    setExtraArgsDisplay(formatArgsForDisplay(profile.extra_args))
  }

  const pickGpu = (device: GpuDevice | null) => {
    if (!device) {
      setForm((prev) => ({
        ...prev,
        gpu_pinning_enabled: false,
        gpu_device_index: null,
        gpu_device_uuid: '',
        cdi_device: '',
      }))
      return
    }
    setForm((prev) => ({
      ...prev,
      gpu_pinning_enabled: true,
      gpu_device_index: device.index,
      gpu_device_uuid: device.uuid,
      cdi_device: device.cdi_device || '',
      gpu_count: Math.max(prev.gpu_count, 1),
    }))
  }

  useEffect(() => {
    if (!form.target_node) return
    setDevicesError(null)
    getGpuDevices(form.target_node)
      .then((data) => {
        const list = data.devices || []
        setDevices(list)
        setForm((prev) => {
          if (
            prev.gpu_device_uuid &&
            list.some((d) => d.uuid === prev.gpu_device_uuid)
          ) {
            return prev
          }
          return {
            ...prev,
            gpu_pinning_enabled: false,
            gpu_device_index: null,
            gpu_device_uuid: '',
            cdi_device: '',
          }
        })
      })
      .catch((err) => {
        setDevices([])
        setDevicesError(
          getErrorMessage(err, 'Could not list GPUs on this node'),
        )
        setForm((prev) => ({ ...prev, gpu_pinning_enabled: false }))
      })
  }, [form.target_node])

  useEffect(() => {
    setProfilesError(null)
    getDeploymentProfiles({
      gallery_model_name: form.gallery_model_name || undefined,
      node: form.target_node || undefined,
      gpu_uuid: form.gpu_device_uuid || undefined,
      model_context: prefill.model_context || undefined,
      weight_bytes: prefill.weight_bytes || undefined,
      model_type: prefill.model_type || undefined,
    })
      .then((data) => {
        setProfiles(data.profiles || [])
        if (data.model_context) setModelContext(data.model_context)
        setForm((prev) => {
          if (prev.deployment_profile) return prev
          const rec =
            data.profiles?.find((p) => p.key === data.recommended) ||
            data.profiles?.find((p) => p.recommended) ||
            data.profiles?.[0]
          if (!rec) return prev
          return {
            ...prev,
            deployment_profile: rec.key,
            cpu_request: rec.cpu_request,
            cpu_limit: rec.cpu_limit,
            memory_request: rec.memory_request,
            memory_limit: rec.memory_limit,
            gpu_count: rec.gpu_count,
            extra_args: rec.extra_args,
          }
        })
        setExtraArgsDisplay((prev) => {
          if (prev) return prev
          const rec =
            data.profiles?.find((p) => p.key === data.recommended) ||
            data.profiles?.[0]
          return rec ? formatArgsForDisplay(rec.extra_args) : prev
        })
      })
      .catch((err) => {
        setProfiles([])
        setProfilesError(
          getErrorMessage(
            err,
            'Could not load deployment profiles. Restart the WeaverAI backend so GET /api/inference/deployment-profiles exists.',
          ),
        )
      })
  }, [
    form.gallery_model_name,
    form.target_node,
    form.gpu_device_uuid,
    prefill.model_context,
    prefill.weight_bytes,
    prefill.model_type,
  ])

  useEffect(() => {
    if (!form.target_node) return
    setVllmPresent(null)
    setVllmCheckError(null)
    getModelGalleryVllmImage(form.target_node, form.gpu_count)
      .then((data) => {
        setVllmPresent(data.present)
        setVllmImage(data.image || '')
      })
      .catch((err) => {
        setVllmPresent(null)
        setVllmCheckError(
          getErrorMessage(err, 'Could not check vLLM image on node'),
        )
      })
  }, [form.target_node, form.gpu_count])

  const deployName = form.name || form.gallery_model_name

  useEffect(() => {
    if (!deployName || !form.create_external_access) return
    let cancelled = false
    getSuggestedExternalHostname(deployName)
      .then((data) => {
        if (cancelled) return
        const suggested = data.hostname || `${deployName}.inference.local`
        setForm((prev) => {
          if (
            !prev.external_hostname ||
            prev.external_hostname === hostnameSuggestionRef.current
          ) {
            hostnameSuggestionRef.current = suggested
            return { ...prev, external_hostname: suggested }
          }
          hostnameSuggestionRef.current = suggested
          return prev
        })
      })
      .catch(() => {
        if (cancelled) return
        const suggested = `${deployName}.inference.local`
        setForm((prev) => {
          if (
            !prev.external_hostname ||
            prev.external_hostname === hostnameSuggestionRef.current
          ) {
            hostnameSuggestionRef.current = suggested
            return { ...prev, external_hostname: suggested }
          }
          hostnameSuggestionRef.current = suggested
          return prev
        })
      })
    return () => {
      cancelled = true
    }
  }, [deployName, form.create_external_access])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.gallery_model_name || !form.target_node) return
    const nameError = validateGalleryK8sName(
      form.name || form.gallery_model_name,
      'Deployment name',
    )
    if (nameError) {
      setError(nameError)
      return
    }
    if (form.gpu_pinning_enabled && form.gpu_device_index == null) {
      setError('Pick a physical GPU, or choose Let Kubernetes choose.')
      return
    }
    const envError = validateEnvVars(form.env_vars)
    if (envError) {
      setError(envError)
      return
    }
    if (vramBand === 'high') {
      const ok = await confirm({
        title: 'High GPU memory reservation',
        message:
          'This deployment may leave too little GPU memory for other workloads and can increase OOM risk. Deploy anyway?',
        confirmLabel: 'Deploy anyway',
        danger: true,
      })
      if (!ok) return
    }
    setBusy(true)
    setError(null)
    try {
      const extra_args = parseArgsFromDisplay(extraArgsDisplay)
      const payload: GalleryDeployConfig = {
        name: form.name || form.gallery_model_name,
        model_source: 'gallery',
        gallery_model_name: form.gallery_model_name,
        target_node: form.target_node,
        namespace: form.namespace,
        replicas: 1,
        cpu_request: form.cpu_request,
        cpu_limit: form.cpu_limit,
        memory_request: form.memory_request,
        memory_limit: form.memory_limit,
        gpu_resource: form.gpu_resource,
        gpu_count: Math.max(0, form.gpu_count),
        extra_args,
        env_vars: form.env_vars.trim() || undefined,
        add_to_gateway: form.add_to_gateway,
        create_external_access: form.create_external_access,
        external_hostname: form.create_external_access
          ? form.external_hostname.trim() || undefined
          : undefined,
        inference_runtime: 'vllm',
        deployment_profile: form.deployment_profile || undefined,
        gpu_pinning_enabled: form.gpu_pinning_enabled,
        gpu_device_index: form.gpu_pinning_enabled
          ? (form.gpu_device_index ?? undefined)
          : undefined,
        gpu_device_uuid: form.gpu_pinning_enabled
          ? form.gpu_device_uuid || undefined
          : undefined,
        cdi_device: form.gpu_pinning_enabled
          ? form.cdi_device || undefined
          : undefined,
        runtime_class_name: form.gpu_pinning_enabled
          ? form.runtime_class_name || 'nvidia'
          : undefined,
      }
      const result = await deployInferenceModel(
        payload as unknown as InferenceDeploymentConfig,
      )
      const routeErr =
        (result as { external_access_error?: string })?.external_access_error ||
        null
      navigate('/inference/models', {
        state: {
          highlight: payload.name,
          externalAccessError: routeErr,
        },
      })
    } catch (err) {
      setError(getErrorMessage(err, 'Deployment failed'))
    } finally {
      setBusy(false)
    }
  }

  if (!prefill.gallery_model_name) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-content">
          <p>
            Select a model from the{' '}
            <Link to="/inference/model-gallery">Model Gallery</Link>.
          </p>
        </div>
      </div>
    )
  }

  const deployBlocked = vllmPresent === false

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Deploy gallery model</h1>
        <p className="page-description">
          Deploy <strong>{form.gallery_model_name}</strong> from node{' '}
          <strong>{form.target_node}</strong> with a deployment profile.
        </p>
      </div>

      <div className="page-content components-content deploy-page-shell">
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
                    <strong>Model</strong> {form.gallery_model_name}
                  </span>
                  <span>
                    <strong>Node</strong> {form.target_node}
                  </span>
                  <span>
                    <strong>Runtime image</strong>{' '}
                    <code>{vllmImage || '—'}</code>
                  </span>
                  <span className="inference-section-meta">
                    {vllmCheckError ||
                      (vllmPresent === null
                        ? 'Checking runtime image…'
                        : vllmPresent
                          ? 'Runtime image is present on the node.'
                          : 'Runtime image is not present on the node.')}
                  </span>
                </div>
                {deployBlocked && (
                  <div className="gpu-operator-warning">
                    Load <code>{vllmImage}</code> with <code>crictl pull</code>{' '}
                    on {form.target_node} before deploying.
                  </div>
                )}
                <div className="form-group">
                  <label htmlFor="gallery-deploy-name">Deployment name</label>
                  <input
                    id="gallery-deploy-name"
                    name="name"
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    required
                    aria-invalid={!!deployNameError}
                    aria-describedby="gallery-deploy-name-hint"
                  />
                  <p
                    id="gallery-deploy-name-hint"
                    className="inference-section-meta"
                  >
                    {deployNameError || GALLERY_NAME_HINT}
                  </p>
                </div>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">Deployment profile</h3>
                <p className="inference-section-lead">
                  Size cards set everyday VRAM share from model weight. Context
                  cards reserve extra KV cache when the model&apos;s native
                  window supports them. Advanced edits every value afterwards.
                </p>
                <p className="inference-section-meta">
                  {modelContext
                    ? `Model native context: ${modelContext.toLocaleString()} tokens (${formatContextTokens(modelContext)}). Profiles above this are capped to it.`
                    : 'Model context unknown — open the deploy form from the Model Gallery so verified metadata is used.'}
                </p>
                {profilesError && (
                  <p className="inference-section-meta">{profilesError}</p>
                )}
                {PROFILE_GROUPS.map((group) => {
                  const items = profiles.filter(
                    (p) => normalizeProfileGroup(p.group) === group.key,
                  )
                  if (!items.length) return null
                  return (
                    <div
                      className="inference-profile-group"
                      key={group.key}
                      role="group"
                      aria-label={group.title}
                    >
                      <div className="inference-profile-group-head">
                        <span className="inference-profile-group-title">
                          {group.title}
                        </span>
                        <span className="inference-section-meta">
                          {group.hint}
                        </span>
                      </div>
                      <div
                        className={`inference-profile-grid inference-profile-grid--${group.key}`}
                      >
                        {items.map((profile) => {
                          const selected =
                            form.deployment_profile === profile.key
                          const disabled = profileCardDisabled(profile)
                          const effectiveLen =
                            profile.effective_max_model_len ??
                            profile.max_model_len
                          const capped =
                            profile.context_capped ??
                            effectiveLen < profile.max_model_len
                          const gpuShare =
                            profile.gpu_memory_utilization != null
                              ? `${(profile.gpu_memory_utilization * 100).toFixed(0)}%`
                              : 'CPU'
                          const band =
                            profile.band ||
                            (group.key === 'by-context'
                              ? formatContextTokens(profile.max_model_len)
                              : '')
                          return (
                            <button
                              type="button"
                              key={profile.key}
                              className={`inference-profile-card${selected ? ' is-selected' : ''}${disabled ? ' is-disabled' : ''}`}
                              disabled={disabled}
                              aria-pressed={selected}
                              title={profile.description}
                              onClick={() => applyProfile(profile)}
                            >
                              <div className="inference-profile-card-title">
                                <span>{profile.label}</span>
                                {profile.recommended ? (
                                  <span className="inference-profile-rec">
                                    Recommended
                                  </span>
                                ) : null}
                              </div>
                              {band ? (
                                <span className="inference-profile-band">
                                  {band}
                                </span>
                              ) : null}
                              <dl className="inference-profile-stats">
                                <div>
                                  <dt>GPU VRAM</dt>
                                  <dd>{gpuShare}</dd>
                                </div>
                                <div>
                                  <dt>Context</dt>
                                  <dd>
                                    {formatContextTokens(effectiveLen)}
                                    {capped ? (
                                      <span
                                        className="inference-profile-capped"
                                        title={`Profile allows ${formatContextTokens(profile.max_model_len)}; capped to the model's native window.`}
                                      >
                                        {' '}
                                        (model max)
                                      </span>
                                    ) : null}
                                  </dd>
                                </div>
                                <div>
                                  <dt>CPU</dt>
                                  <dd>
                                    {profile.cpu_request}–{profile.cpu_limit}
                                  </dd>
                                </div>
                                <div>
                                  <dt>RAM</dt>
                                  <dd>
                                    {formatK8sMemory(profile.memory_request)}–
                                    {formatK8sMemory(profile.memory_limit)}
                                  </dd>
                                </div>
                              </dl>
                              <p
                                className="inference-profile-good-for"
                                title={profile.good_for}
                              >
                                {profile.good_for}
                              </p>
                              {disabled && profile.unavailable_reason && (
                                <p className="inference-profile-reason">
                                  {profile.unavailable_reason}
                                </p>
                              )}
                            </button>
                          )
                        })}
                      </div>
                    </div>
                  )
                })}
              </div>

              <div className="form-section">
                <h3 className="form-section-title">GPU</h3>
                {devicesError && (
                  <p className="inference-section-meta">{devicesError}</p>
                )}
                <div className="inference-profile-grid">
                  <button
                    type="button"
                    className={`inference-profile-card${schedulerChoose ? ' is-selected' : ''}`}
                    onClick={() => pickGpu(null)}
                  >
                    <div className="inference-profile-card-title">
                      Let Kubernetes choose
                    </div>
                    <p>
                      Request <code>nvidia.com/gpu</code> and let the device
                      plugin pick a slot.
                    </p>
                  </button>
                  {devices.map((device) => {
                    const selected = form.gpu_device_uuid === device.uuid
                    return (
                      <button
                        type="button"
                        key={device.uuid}
                        className={`inference-profile-card${selected ? ' is-selected' : ''}`}
                        onClick={() => pickGpu(device)}
                      >
                        <div className="inference-profile-card-title">
                          GPU {device.index} · {device.name}
                        </div>
                        <p>
                          {formatMib(device.memory_free_mib)} free of{' '}
                          {formatMib(device.memory_total_mib)}
                        </p>
                        <p className="inference-section-meta">
                          Committed VRAM{' '}
                          {formatPercent(device.committed_utilization)}
                          {device.processes.length
                            ? ` · ${device.processes.length} process${device.processes.length === 1 ? '' : 'es'}`
                            : ' · idle'}
                          {device.cdi_device
                            ? ' · CDI'
                            : device.index === 0
                              ? ' · GPU 0, CDI not required'
                              : ' · CUDA pin, CDI optional'}
                        </p>
                        {selected && projectedUtil != null && (
                          <p className="inference-section-meta">
                            Projected VRAM reservation:{' '}
                            {formatPercent(projectedUtil)}
                          </p>
                        )}
                        {selected && vramBand === 'warn' && (
                          <p className="gpu-operator-warning">
                            Warning: this reservation is high. Other workloads
                            on this card may have little GPU memory left.
                          </p>
                        )}
                        {selected && vramBand === 'high' && (
                          <p className="gpu-operator-warning" role="alert">
                            Warning: this deployment may leave too little GPU
                            memory for other workloads and can increase OOM
                            risk. You will need to confirm before Deploy.
                          </p>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">Summary</h3>
                <ul className="inference-gallery-contract">
                  <li>
                    Profile <strong>{selectedProfile?.label || '—'}</strong> ·
                    CPU {form.cpu_request}/{form.cpu_limit} · memory{' '}
                    {form.memory_request}/{form.memory_limit}
                    {selectedProfile
                      ? ` · context ${formatContextTokens(
                          selectedProfile.effective_max_model_len ??
                            selectedProfile.max_model_len,
                        )} tokens`
                      : ''}
                  </li>
                  <li>
                    {form.gpu_pinning_enabled && selectedGpu
                      ? `Pin to GPU ${selectedGpu.index} (${selectedGpu.name}) with CUDA_VISIBLE_DEVICES${
                          form.cdi_device ? ' + CDI' : ''
                        }`
                      : 'No pin — scheduler GPU request'}
                  </li>
                  {projectedUtil != null && (
                    <li>
                      Projected VRAM reservation:{' '}
                      {formatPercent(projectedUtil)}. Recommended maximum:{' '}
                      {formatPercent(GPU_UTIL_SOFT_CAP)}
                      {vramBand === 'high'
                        ? '. High OOM risk — confirm before deploying.'
                        : vramBand === 'warn'
                          ? '. Reservation is high.'
                          : ''}
                    </li>
                  )}
                </ul>
              </div>

              <div className="form-section">
                <h3 className="form-section-title">External access</h3>
                <div className="form-group inference-toggle-field">
                  <label
                    className="gpu-custom-toggle inference-toggle-row"
                    htmlFor="gallery-external-access"
                  >
                    <span className="inference-toggle-text">
                      Create HTTPRoute for external access
                    </span>
                    <input
                      id="gallery-external-access"
                      type="checkbox"
                      checked={form.create_external_access}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          create_external_access: e.target.checked,
                        })
                      }
                    />
                  </label>
                </div>
                {form.create_external_access && (
                  <div className="form-group">
                    <label htmlFor="gallery-external-hostname">
                      Hostname (HTTPRoute)
                    </label>
                    <input
                      id="gallery-external-hostname"
                      value={form.external_hostname}
                      onChange={(e) =>
                        setForm({ ...form, external_hostname: e.target.value })
                      }
                      placeholder="model.example.com"
                      required
                    />
                    <p className="inference-section-meta">
                      Editable hostname for the Gateway HTTPRoute. Auto-filled
                      from the deployment name; change it before deploy if
                      needed.
                    </p>
                  </div>
                )}
                <div className="form-group inference-toggle-field">
                  <label
                    className="gpu-custom-toggle inference-toggle-row"
                    htmlFor="gallery-add-to-gateway"
                  >
                    <span className="inference-toggle-text">
                      Add to LiteLLM gateway after deploy
                    </span>
                    <input
                      id="gallery-add-to-gateway"
                      type="checkbox"
                      checked={form.add_to_gateway}
                      onChange={(e) =>
                        setForm({ ...form, add_to_gateway: e.target.checked })
                      }
                    />
                  </label>
                </div>
              </div>

              <div className="form-section">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setShowAdvanced((v) => !v)}
                >
                  {showAdvanced ? 'Hide advanced' : 'Advanced'}
                </button>
                {showAdvanced && (
                  <div className="inference-advanced-block">
                    <div className="form-row">
                      <div className="form-group">
                        <label>CPU request</label>
                        <input
                          value={form.cpu_request}
                          onChange={(e) =>
                            setForm({ ...form, cpu_request: e.target.value })
                          }
                        />
                      </div>
                      <div className="form-group">
                        <label>CPU limit</label>
                        <input
                          value={form.cpu_limit}
                          onChange={(e) =>
                            setForm({ ...form, cpu_limit: e.target.value })
                          }
                        />
                      </div>
                    </div>
                    <div className="form-row">
                      <div className="form-group">
                        <label>Memory request</label>
                        <input
                          value={form.memory_request}
                          onChange={(e) =>
                            setForm({ ...form, memory_request: e.target.value })
                          }
                        />
                      </div>
                      <div className="form-group">
                        <label>Memory limit</label>
                        <input
                          value={form.memory_limit}
                          onChange={(e) =>
                            setForm({ ...form, memory_limit: e.target.value })
                          }
                        />
                      </div>
                    </div>
                    <div className="form-row">
                      <div className="form-group">
                        <label>GPU resource</label>
                        <input
                          value={form.gpu_resource}
                          onChange={(e) =>
                            setForm({ ...form, gpu_resource: e.target.value })
                          }
                        />
                      </div>
                      <div className="form-group">
                        <label>GPU count</label>
                        <input
                          type="number"
                          min={0}
                          value={form.gpu_count}
                          onChange={(e) =>
                            setForm({
                              ...form,
                              gpu_count: Number(e.target.value),
                            })
                          }
                        />
                      </div>
                    </div>
                    <div className="form-group">
                      <label>Runtime class</label>
                      <input
                        value={form.runtime_class_name}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            runtime_class_name: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label>CDI device (optional)</label>
                      <input
                        value={form.cdi_device}
                        onChange={(e) =>
                          setForm({ ...form, cdi_device: e.target.value })
                        }
                        placeholder="Leave empty on a single GPU, or GPU 0"
                      />
                    </div>
                    <div className="form-group">
                      <label>vLLM extra args</label>
                      <textarea
                        className="gallery-vllm-args"
                        rows={6}
                        spellCheck={false}
                        value={extraArgsDisplay}
                        onChange={(e) => setExtraArgsDisplay(e.target.value)}
                      />
                    </div>
                    <div className="form-group">
                      <label>Environment variables</label>
                      <textarea
                        className="gallery-vllm-args"
                        rows={4}
                        spellCheck={false}
                        value={form.env_vars}
                        onChange={(e) =>
                          setForm({ ...form, env_vars: e.target.value })
                        }
                      />
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="modal-footer">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => navigate('/inference/model-gallery')}
                disabled={busy}
              >
                Back
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={busy || deployBlocked || !!deployNameError}
              >
                {busy ? 'Deploying…' : 'Deploy'}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

export default GalleryDeployPage
