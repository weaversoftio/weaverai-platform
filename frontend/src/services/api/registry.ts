import { api } from './client'

export const listRegistryCredentials = async () => {
  const { data } = await api.get('/api/registry-credentials')
  return data
}

export const createRegistryCredential = async (
  payload: Record<string, unknown>,
) => {
  const { data } = await api.post('/api/registry-credentials', payload)
  return data
}

export const deleteRegistryCredential = async (id: number): Promise<void> => {
  await api.delete(`/api/registry-credentials/${id}`)
}

export const syncRegistryCredential = async (
  id: number,
  namespaces: string[],
) => {
  const { data } = await api.post(`/api/registry-credentials/${id}/sync`, {
    namespaces,
  })
  return data
}
