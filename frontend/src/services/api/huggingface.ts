import { api } from './client'

export const ensureHuggingFacePvc = async (
  payload: Record<string, unknown> = {},
) => {
  const { data } = await api.post('/api/huggingface/ensure-pvc', {
    namespace: 'inference',
    ...payload,
  })
  return data
}

export const startHuggingFaceDownload = async (
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post('/api/huggingface/download', payload)
  return data
}

export const getHuggingFaceJobs = async (namespace = 'inference') => {
  const { data } = await api.get('/api/huggingface/jobs', {
    params: { namespace },
  })
  return data
}

export const getHuggingFaceJobLogs = async (
  jobName: string,
  namespace = 'inference',
  tailLines = 500,
) => {
  const { data } = await api.get(
    `/api/huggingface/jobs/${encodeURIComponent(jobName)}/logs`,
    { params: { namespace, tail_lines: tailLines } },
  )
  return data
}

export const deleteHuggingFaceJob = async (
  jobName: string,
  namespace = 'inference',
) => {
  const { data } = await api.delete(
    `/api/huggingface/jobs/${encodeURIComponent(jobName)}`,
    { params: { namespace } },
  )
  return data
}

export const stopHuggingFaceJob = async (
  jobName: string,
  namespace = 'inference',
) => {
  const { data } = await api.post(
    `/api/huggingface/jobs/${encodeURIComponent(jobName)}/stop`,
    null,
    { params: { namespace } },
  )
  return data
}

export const deleteHuggingFacePvc = async (
  pvcName: string,
  namespace = 'inference',
) => {
  const { data } = await api.delete(
    `/api/huggingface/pvcs/${encodeURIComponent(pvcName)}`,
    { params: { namespace } },
  )
  return data
}

export const getHuggingFaceModels = async (
  namespace = 'inference',
  refresh = false,
) => {
  const { data } = await api.get('/api/huggingface/models', {
    params: { namespace, refresh },
  })
  return data
}
