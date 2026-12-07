import { describe, it, expect, vi, beforeEach } from 'vitest'

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}))
vi.mock('./client', () => ({ api }))

import {
  createGatewayModel,
  deleteGatewayModel,
  getGatewayCatalog,
  listGatewayModelEntries,
  testGatewayModel,
  updateGatewayModel,
} from './gatewayModels'

describe('gateway model API client', () => {
  beforeEach(() => vi.resetAllMocks())

  it('hits the admin routes with the right verbs', async () => {
    api.get.mockResolvedValue({ data: { providers: [], models: [] } })
    api.post.mockResolvedValue({ data: { ok: true } })
    api.patch.mockResolvedValue({ data: {} })
    api.delete.mockResolvedValue({ data: null })
    await getGatewayCatalog()
    await listGatewayModelEntries()
    const body = {
      display_name: 'a',
      provider: 'openai',
      model: 'gpt-4o',
      credentials: {},
      limits: {},
    }
    await createGatewayModel(body)
    await testGatewayModel(body)
    await updateGatewayModel('id 1', { limits: { rpm: 5 } })
    await deleteGatewayModel('id 1')
    expect(api.get).toHaveBeenNthCalledWith(1, '/api/gateway/models/catalog')
    expect(api.get).toHaveBeenNthCalledWith(2, '/api/gateway/models')
    expect(api.post).toHaveBeenNthCalledWith(1, '/api/gateway/models', body)
    expect(api.post).toHaveBeenNthCalledWith(
      2,
      '/api/gateway/models/test',
      body,
    )
    expect(api.patch).toHaveBeenCalledWith('/api/gateway/models/id%201', {
      limits: { rpm: 5 },
    })
    expect(api.delete).toHaveBeenCalledWith('/api/gateway/models/id%201')
  })
})
