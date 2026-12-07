import { api } from './client'
import type {
  GatewayModel,
  InferenceDeployment,
  InferenceDeploymentConfig,
  InferenceModelIssue,
  InferenceMonitoringRulesResponse,
  InferenceMonitoringRulesUpdate,
  InferenceMonitoringSnapshot,
  InferenceMonitoringSummary,
  MonitoringAttentionItem,
  ModelGalleryResponse,
  ModelGalleryVllmImageResponse,
  ModelGalleryNodeCapacityResponse,
  DeploymentProfilesResponse,
  NodeGpuDevicesResponse,
} from '@/types/domain'

export const getInferenceDeployments = async (): Promise<
  InferenceDeployment[]
> => {
  const { data } = await api.get('/api/inference')
  return data
}

export const deployInferenceModel = async (
  config: InferenceDeploymentConfig,
) => {
  const { data } = await api.post('/api/inference/deploy', config)
  return data
}

export const getInferenceModelSourceNodes = async () => {
  const { data } = await api.get('/api/inference/model-sources/nodes')
  return data
}

export const getInferenceMonitoringSummary = async (
  hours = 24,
): Promise<InferenceMonitoringSummary> => {
  const { data } = await api.get('/api/inference/monitoring/summary', {
    params: { hours },
  })
  return data
}

export const getInferenceMonitoringAttention = async (): Promise<{
  items: MonitoringAttentionItem[]
}> => {
  const { data } = await api.get('/api/inference/monitoring/attention')
  return data
}

export const getModelGallery = async (
  node?: string,
  includeGpu = true,
): Promise<ModelGalleryResponse> => {
  const params: Record<string, string | boolean> = {}
  if (node) params.node = node
  params.include_gpu = includeGpu
  const { data } = await api.get('/api/inference/model-gallery', { params })
  return data
}

export const deleteModelGalleryEntry = async (
  directoryName: string,
  node: string,
) => {
  const { data } = await api.delete(
    `/api/inference/model-gallery/${encodeURIComponent(directoryName)}`,
    { params: { node } },
  )
  return data as {
    success: boolean
    message: string
    node: string
    directory_name: string
    deleted_path: string
  }
}

export const getSuggestedExternalHostname = async (
  name: string,
): Promise<{ hostname: string }> => {
  const { data } = await api.get('/api/inference/suggested-external-hostname', {
    params: { name },
  })
  return data
}

export const getModelGalleryVllmImage = async (
  node: string,
  gpuCount = 1,
): Promise<ModelGalleryVllmImageResponse> => {
  const { data } = await api.get('/api/inference/model-gallery/vllm-image', {
    params: { node, gpu_count: gpuCount },
  })
  return data
}

export const getModelGalleryNodeCapacity = async (
  node?: string,
): Promise<ModelGalleryNodeCapacityResponse> => {
  const params = node ? { node } : undefined
  const { data } = await api.get('/api/inference/model-gallery/node-capacity', {
    params,
  })
  return data
}

export const getDeploymentProfiles = async (params: {
  gallery_model_name?: string
  node?: string
  gpu_uuid?: string
  /** Model `max_position_embeddings` from gallery metadata. */
  model_context?: number
  weight_bytes?: number
  model_type?: string
}): Promise<DeploymentProfilesResponse> => {
  const { data } = await api.get('/api/inference/deployment-profiles', {
    params,
  })
  return data
}

export const getGpuDevices = async (
  node: string,
): Promise<NodeGpuDevicesResponse> => {
  const { data } = await api.get('/api/inference/gpu-devices', {
    params: { node },
  })
  return data
}

export const getInferenceDeployment = async (
  name: string,
): Promise<InferenceDeployment> => {
  const { data } = await api.get(`/api/inference/${name}`)
  return data
}

export const getInferenceDeploymentStatus = async (name: string) => {
  const { data } = await api.get(`/api/inference/${name}/status`)
  return data
}

export const updateInferenceDeployment = async (
  name: string,
  config: InferenceDeploymentConfig,
) => {
  const { data } = await api.put(`/api/inference/${name}`, config)
  return data
}

export const deleteInferenceDeployment = async (
  name: string,
  id: number | null = null,
) => {
  const { data } =
    id != null
      ? await api.delete(`/api/inference/id/${id}`)
      : await api.delete(`/api/inference/${name}`)
  return data
}

export const restartInferenceDeployment = async (name: string) => {
  const { data } = await api.post(`/api/inference/${name}/restart`)
  return data
}

export const stopInferenceDeployment = async (name: string) => {
  const { data } = await api.post(`/api/inference/${name}/stop`)
  return data
}

export const getInferenceDeploymentLogs = async (
  name: string,
  podName: string | null = null,
  tailLines = 500,
) => {
  const params: Record<string, unknown> = { tail_lines: tailLines }
  if (podName) {
    params.pod_name = podName
  }
  const { data } = await api.get(`/api/inference/${name}/logs`, { params })
  return data
}

export const createInferenceHttpRoute = async (
  name: string,
  opts?: { hostname?: string },
) => {
  const body =
    opts?.hostname && opts.hostname.trim()
      ? { hostname: opts.hostname.trim() }
      : {}
  const { data } = await api.post(`/api/inference/${name}/httproute`, body)
  return data
}

export const addInferenceModelToGateway = async (name: string) => {
  const { data } = await api.post(`/api/inference/${name}/add-to-gateway`)
  return data
}

export const getInferenceMonitoring =
  async (): Promise<InferenceMonitoringSnapshot> => {
    const { data } = await api.get('/api/inference/monitoring')
    return data
  }

export const getInferenceMonitoringRules =
  async (): Promise<InferenceMonitoringRulesResponse> => {
    const { data } = await api.get('/api/inference/monitoring/rules')
    return data
  }

export const updateInferenceMonitoringRules = async (
  body: InferenceMonitoringRulesUpdate,
): Promise<InferenceMonitoringRulesResponse> => {
  const { data } = await api.put('/api/inference/monitoring/rules', body)
  return data
}

export const getInferenceMonitoringIssues = async (
  includeAcknowledged = false,
): Promise<{ issues: InferenceModelIssue[] }> => {
  const { data } = await api.get('/api/inference/monitoring/issues', {
    params: { include_acknowledged: includeAcknowledged },
  })
  return data
}

export const acknowledgeInferenceMonitoringIssue = async (
  issueId: number,
  note?: string,
): Promise<InferenceModelIssue> => {
  const { data } = await api.post(
    `/api/inference/monitoring/issues/${issueId}/acknowledge`,
    { note },
  )
  return data
}

/** Models registered on the LiteLLM gateway. 502 = gateway not installed. */
export const getGatewayModels = async (): Promise<{
  models: GatewayModel[]
}> => {
  const { data } = await api.get('/api/inference/gateway-models')
  return data
}
