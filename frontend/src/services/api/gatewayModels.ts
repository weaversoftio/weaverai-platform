import { api } from './client'
import type {
  GatewayCatalogProvider,
  GatewayModelCreate,
  GatewayModelEntry,
  GatewayModelUpdate,
  GatewayTestResult,
} from '@/types/domain'

const base = '/api/gateway/models'

export const getGatewayCatalog = async (): Promise<{
  providers: GatewayCatalogProvider[]
}> => {
  const { data } = await api.get(`${base}/catalog`)
  return data
}

/** Admin-only. 409 = gateway not installed, 502 = unreachable. */
export const listGatewayModelEntries = async (): Promise<{
  models: GatewayModelEntry[]
}> => {
  const { data } = await api.get(base)
  return data
}

export const createGatewayModel = async (
  payload: GatewayModelCreate,
): Promise<{ model_id: string | null; model_name: string }> => {
  const { data } = await api.post(base, payload)
  return data
}

export const testGatewayModel = async (
  payload: GatewayModelCreate,
): Promise<GatewayTestResult> => {
  const { data } = await api.post(`${base}/test`, payload)
  return data
}

export const updateGatewayModel = async (
  modelId: string,
  payload: GatewayModelUpdate,
) => {
  const { data } = await api.patch(
    `${base}/${encodeURIComponent(modelId)}`,
    payload,
  )
  return data
}

export const deleteGatewayModel = async (modelId: string): Promise<void> => {
  await api.delete(`${base}/${encodeURIComponent(modelId)}`)
}
