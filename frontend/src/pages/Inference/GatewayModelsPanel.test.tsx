// frontend/src/pages/Inference/GatewayModelsPanel.test.tsx
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import GatewayModelsPanel from './GatewayModelsPanel'

const api = vi.hoisted(() => ({
  list: vi.fn(),
  legacy: vi.fn(),
  del: vi.fn(),
  confirm: vi.fn(),
  isAdmin: true,
}))

vi.mock('@/services/api', () => ({
  listGatewayModelEntries: () => api.list(),
  getGatewayModels: () => api.legacy(),
  deleteGatewayModel: (id: string) => api.del(id),
}))
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: api.isAdmin, isViewer: !api.isAdmin }),
}))
vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => api.confirm,
}))
vi.mock('./GatewayModelModal', () => ({
  default: ({
    editing,
    onSaved,
  }: {
    editing?: { model_name: string }
    onSaved: (saved?: unknown) => void
  }) => (
    <div role="dialog">
      {editing ? `edit ${editing.model_name}` : 'add'}
      <button
        onClick={() =>
          onSaved(
            editing
              ? undefined
              : {
                  model_id: 'id-new',
                  model_name: 'fresh',
                  provider: 'openai',
                  backing_model: 'gpt-4o',
                  has_api_key: true,
                  db_model: true,
                },
          )
        }
      >
        mock-save
      </button>
    </div>
  ),
}))

const entry = (over = {}) => ({
  model_id: 'id-1',
  model_name: 'gpt4o',
  provider: 'openai',
  backing_model: 'openai/gpt-4o',
  api_base: null,
  mode: 'chat',
  max_budget: 25,
  budget_duration: '30d',
  rpm: 60,
  tpm: null,
  has_api_key: true,
  ...over,
})

describe('GatewayModelsPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.isAdmin = true
    api.confirm.mockResolvedValue(true)
  })

  it('admin sees the rows, limits, and an Add model button even when empty', async () => {
    api.list.mockResolvedValue({ models: [entry()] })
    const { unmount } = render(<GatewayModelsPanel />)
    expect(await screen.findByText('gpt4o')).toBeInTheDocument()
    expect(screen.getByText(/\$25 \/ 30d/)).toBeInTheDocument()
    expect(screen.getByText(/60 rpm/)).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /add model/i }),
    ).toBeInTheDocument()
    unmount()

    api.list.mockResolvedValue({ models: [] })
    render(<GatewayModelsPanel />)
    expect(
      await screen.findByRole('button', { name: /add model/i }),
    ).toBeInTheDocument()
  })

  it('opens the wizard from Add model and the editor from Edit', async () => {
    api.list.mockResolvedValue({ models: [entry()] })
    render(<GatewayModelsPanel />)
    fireEvent.click(await screen.findByRole('button', { name: /add model/i }))
    expect(screen.getByRole('dialog')).toHaveTextContent('add')
    fireEvent.click(screen.getByRole('button', { name: /edit gpt4o/i }))
    expect(screen.getByRole('dialog')).toHaveTextContent('edit gpt4o')
  })

  it('deletes only after confirmation, then reloads', async () => {
    api.list.mockResolvedValue({ models: [entry()] })
    api.del.mockResolvedValue(undefined)
    render(<GatewayModelsPanel />)
    api.confirm.mockResolvedValueOnce(false)
    fireEvent.click(
      await screen.findByRole('button', { name: /delete gpt4o/i }),
    )
    await waitFor(() => expect(api.confirm).toHaveBeenCalledTimes(1))
    expect(api.del).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: /delete gpt4o/i }))
    await waitFor(() => expect(api.del).toHaveBeenCalledWith('id-1'))
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(2))
  })

  it('shows Edit/Delete unless the model is config-managed', async () => {
    api.list.mockResolvedValue({
      models: [
        entry({ model_name: 'cfg', model_id: 'c1', db_model: false }),
        entry({ model_name: 'dbm', model_id: 'd1', db_model: true }),
        entry({ model_name: 'unk', model_id: 'u1' }),
      ],
    })
    render(<GatewayModelsPanel />)
    await screen.findByText('cfg')
    expect(screen.queryByRole('button', { name: /edit cfg/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /delete cfg/i })).toBeNull()
    expect(screen.getByText('Managed in config')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /edit dbm/i }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /delete unk/i }),
    ).toBeInTheDocument()
  })

  it('warns in the delete confirmation for in-cluster endpoints', async () => {
    api.list.mockResolvedValue({
      models: [
        entry({ api_base: 'http://vllm.platform.svc.cluster.local/v1' }),
      ],
    })
    api.confirm.mockResolvedValue(false)
    render(<GatewayModelsPanel />)
    fireEvent.click(
      await screen.findByRole('button', { name: /delete gpt4o/i }),
    )
    await waitFor(() => expect(api.confirm).toHaveBeenCalled())
    expect(api.confirm.mock.calls[0][0].message).toContain(
      'only removes the gateway entry',
    )
  })

  it('shows a newly added model at once, before the gateway lists it, and never twice', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      api.list.mockResolvedValue({ models: [entry()] })
      render(<GatewayModelsPanel />)
      fireEvent.click(await screen.findByRole('button', { name: /add model/i }))
      fireEvent.click(screen.getByRole('button', { name: 'mock-save' }))
      expect(await screen.findByText('fresh')).toBeInTheDocument()

      // The gateway lists it a few seconds later.
      api.list.mockResolvedValue({
        models: [entry(), entry({ model_id: 'id-new', model_name: 'fresh' })],
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100)
      })
      await waitFor(() => expect(screen.getAllByText('fresh')).toHaveLength(1))
    } finally {
      vi.useRealTimers()
    }
  })

  it('removes a deleted model at once even while the gateway still lists it', async () => {
    api.list.mockResolvedValue({ models: [entry()] }) // stays listed
    api.del.mockResolvedValue(undefined)
    render(<GatewayModelsPanel />)
    fireEvent.click(
      await screen.findByRole('button', { name: /delete gpt4o/i }),
    )
    await waitFor(() => expect(api.del).toHaveBeenCalledWith('id-1'))
    await waitFor(() => expect(screen.queryByText('gpt4o')).toBeNull())
  })

  it('hides itself when the gateway is unavailable', async () => {
    api.list.mockRejectedValue({ response: { status: 409 } })
    const { container } = render(<GatewayModelsPanel />)
    await waitFor(() => expect(api.list).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('viewers get the read-only table from the old endpoint, with no buttons', async () => {
    api.isAdmin = false
    api.legacy.mockResolvedValue({
      models: [{ model_name: 'gpt4o', provider: 'openai', backing_model: 'x' }],
    })
    render(<GatewayModelsPanel />)
    expect(await screen.findByText('gpt4o')).toBeInTheDocument()
    expect(api.list).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /add model/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /delete/i })).toBeNull()
  })

  it('viewers see nothing when the legacy list is empty', async () => {
    api.isAdmin = false
    api.legacy.mockResolvedValue({ models: [] })
    const { container } = render(<GatewayModelsPanel />)
    await waitFor(() => expect(api.legacy).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })
})
