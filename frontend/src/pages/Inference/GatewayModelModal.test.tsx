import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import GatewayModelModal from './GatewayModelModal'

const api = vi.hoisted(() => ({
  catalog: vi.fn(),
  create: vi.fn(),
  test: vi.fn(),
  update: vi.fn(),
}))

vi.mock('@/services/api', () => ({
  getGatewayCatalog: () => api.catalog(),
  createGatewayModel: (p: unknown) => api.create(p),
  testGatewayModel: (p: unknown) => api.test(p),
  updateGatewayModel: (id: string, p: unknown) => api.update(id, p),
}))

const catalog = {
  providers: [
    {
      id: 'openai',
      label: 'OpenAI',
      allow_custom_model: true,
      fields: [
        {
          key: 'api_key',
          label: 'API key',
          required: true,
          secret: true,
          placeholder: '',
        },
        {
          key: 'api_base',
          label: 'API base URL',
          required: false,
          secret: false,
          placeholder: '',
        },
      ],
      models: [
        { id: 'gpt-4o', mode: 'chat' },
        { id: 'text-embedding-3-small', mode: 'embedding' },
      ],
    },
    {
      id: 'azure',
      label: 'Azure OpenAI',
      allow_custom_model: true,
      fields: [
        {
          key: 'api_key',
          label: 'API key',
          required: true,
          secret: true,
          placeholder: '',
        },
        {
          key: 'api_base',
          label: 'API base URL',
          required: true,
          secret: false,
          placeholder: '',
        },
        {
          key: 'api_version',
          label: 'API version',
          required: true,
          secret: false,
          placeholder: '',
        },
      ],
      models: [],
    },
  ],
}

const next = () =>
  fireEvent.click(screen.getByRole('button', { name: /^next$/i }))
const pick = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })

async function openAndPickOpenAI(onClose = vi.fn(), onSaved = vi.fn()) {
  render(<GatewayModelModal onClose={onClose} onSaved={onSaved} />)
  await screen.findByLabelText('Provider')
  pick('Provider', 'openai')
  next()
  pick('Model', 'gpt-4o')
  next()
}

describe('GatewayModelModal (add)', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.catalog.mockResolvedValue(catalog)
  })

  it('Next is disabled until a provider is chosen, and providers can be filtered', async () => {
    render(<GatewayModelModal onClose={vi.fn()} onSaved={vi.fn()} />)
    await screen.findByLabelText('Provider')
    expect(screen.getByRole('button', { name: /^next$/i })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Search providers'), {
      target: { value: 'azu' },
    })
    expect(
      screen.getByRole('option', { name: 'Azure OpenAI' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'OpenAI' })).toBeNull()
  })

  it("lists only the chosen provider's models and allows a custom model id", async () => {
    render(<GatewayModelModal onClose={vi.fn()} onSaved={vi.fn()} />)
    await screen.findByLabelText('Provider')
    pick('Provider', 'openai')
    next()
    expect(screen.getByRole('option', { name: 'gpt-4o' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^next$/i })).toBeDisabled()
    fireEvent.click(screen.getByLabelText(/use a custom model id/i))
    fireEvent.change(screen.getByLabelText('Model ID'), {
      target: { value: 'my-ft' },
    })
    expect(screen.getByRole('button', { name: /^next$/i })).toBeEnabled()
  })

  it('shows provider-specific fields and blocks Next until required ones are filled', async () => {
    render(<GatewayModelModal onClose={vi.fn()} onSaved={vi.fn()} />)
    await screen.findByLabelText('Provider')
    pick('Provider', 'azure')
    next()
    fireEvent.click(screen.getByLabelText(/use a custom model id/i))
    fireEvent.change(screen.getByLabelText('Model ID'), {
      target: { value: 'my-deployment' },
    })
    next()
    expect(screen.getByLabelText('API version')).toBeInTheDocument()
    expect(screen.getByLabelText('API key')).toHaveAttribute('type', 'password')
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'az' },
    })
    expect(screen.getByRole('button', { name: /^next$/i })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'k' },
    })
    fireEvent.change(screen.getByLabelText('API base URL'), {
      target: { value: 'https://r.openai.azure.com' },
    })
    fireEvent.change(screen.getByLabelText('API version'), {
      target: { value: '2024-06-01' },
    })
    expect(screen.getByRole('button', { name: /^next$/i })).toBeEnabled()
  })

  it('rejects a display name the API would refuse', async () => {
    await openAndPickOpenAI()
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'k' },
    })
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'has space' },
    })
    expect(screen.getByRole('button', { name: /^next$/i })).toBeDisabled()
    expect(screen.getByText(/letters, numbers/i)).toBeInTheDocument()
  })

  it('creates the model with the exact payload and reports success', async () => {
    const onSaved = vi.fn()
    api.create.mockResolvedValue({ model_id: 'id-1', model_name: 'gpt4o' })
    await openAndPickOpenAI(vi.fn(), onSaved)
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    next()
    fireEvent.change(screen.getByLabelText('Budget (USD)'), {
      target: { value: '25' },
    })
    fireEvent.change(screen.getByLabelText('Budget period'), {
      target: { value: '30d' },
    })
    fireEvent.change(screen.getByLabelText('Requests per minute'), {
      target: { value: '60' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^add$/i }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(api.create).toHaveBeenCalledWith({
      display_name: 'gpt4o',
      provider: 'openai',
      model: 'gpt-4o',
      credentials: { api_key: 'sk-1' },
      limits: { max_budget: 25, budget_duration: '30d', rpm: 60, tpm: null },
      mode: 'chat',
    })
  })

  it('a budget period without a budget blocks Add', async () => {
    await openAndPickOpenAI()
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    next()
    fireEvent.change(screen.getByLabelText('Budget period'), {
      target: { value: '30d' },
    })
    expect(screen.getByRole('button', { name: /^add$/i })).toBeDisabled()
  })

  it('Test connection shows the result; Add errors are shown and do not close', async () => {
    const onSaved = vi.fn()
    api.test.mockResolvedValue({ ok: false, message: 'bad key' })
    api.create.mockRejectedValue({
      isAxiosError: true,
      response: {
        data: { detail: "A gateway model named 'gpt4o' already exists" },
      },
    })
    await openAndPickOpenAI(vi.fn(), onSaved)
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    next()
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    expect(await screen.findByText(/bad key/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^add$/i }))
    expect(await screen.findByText(/already exists/)).toBeInTheDocument()
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('Test connection is available on the credentials step, gated by its required fields, and the result clears when a field changes', async () => {
    api.test.mockResolvedValue({ ok: true, message: 'Connection successful' })
    await openAndPickOpenAI()
    const testBtn = screen.getByRole('button', { name: /test connection/i })
    expect(testBtn).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    expect(testBtn).toBeEnabled()
    fireEvent.click(testBtn)
    expect(
      await screen.findByText(/connection successful/i),
    ).toBeInTheDocument()
    expect(api.test).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: 'openai',
        model: 'gpt-4o',
        credentials: { api_key: 'sk-1' },
      }),
    )
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-2' },
    })
    expect(screen.queryByText(/connection successful/i)).toBeNull()
  })

  it('colours the connection result: green on success, red on failure, amber when unsupported', async () => {
    await openAndPickOpenAI()
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    const testBtn = screen.getByRole('button', { name: /test connection/i })
    api.test.mockResolvedValueOnce({
      ok: true,
      message: 'Connection successful',
    })
    fireEvent.click(testBtn)
    expect(await screen.findByRole('status')).toHaveClass('gw-result-ok')
    api.test.mockResolvedValueOnce({ ok: false, message: 'bad key' })
    fireEvent.click(testBtn)
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveClass('gw-result-fail'),
    )
    api.test.mockResolvedValueOnce({ ok: null, message: 'cannot test' })
    fireEvent.click(testBtn)
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveClass('gw-result-info'),
    )
  })

  it('an unsupported connection test says so instead of failing', async () => {
    api.test.mockResolvedValue({
      ok: null,
      message: 'This gateway version cannot test connections.',
    })
    await openAndPickOpenAI()
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: 'gpt4o' },
    })
    fireEvent.change(screen.getByLabelText('API key'), {
      target: { value: 'sk-1' },
    })
    next()
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    expect(
      await screen.findByText(/cannot test connections/),
    ).toBeInTheDocument()
  })

  it('shows a clear message when the catalog cannot be loaded', async () => {
    api.catalog.mockRejectedValue(new Error('x'))
    render(<GatewayModelModal onClose={vi.fn()} onSaved={vi.fn()} />)
    expect(
      await screen.findByText(/could not load providers/i),
    ).toBeInTheDocument()
  })
})

describe('GatewayModelModal (edit)', () => {
  const editing = {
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
  }

  beforeEach(() => {
    vi.resetAllMocks()
    api.catalog.mockResolvedValue(catalog)
  })

  it('opens on the credentials step, prefilled, and a blank key is not sent', async () => {
    const onSaved = vi.fn()
    api.update.mockResolvedValue({ model_id: 'id-1', model_name: 'gpt4o' })
    render(
      <GatewayModelModal
        editing={editing}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    )
    expect(await screen.findByLabelText('Display name')).toHaveValue('gpt4o')
    expect(screen.getByLabelText('API key')).toHaveValue('')
    expect(screen.getByLabelText('API key')).toHaveAttribute(
      'placeholder',
      'Leave blank to keep',
    )
    next()
    expect(screen.getByLabelText('Budget (USD)')).toHaveValue(25)
    fireEvent.change(screen.getByLabelText('Requests per minute'), {
      target: { value: '10' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(api.update).toHaveBeenCalledWith('id-1', {
      credentials: {},
      limits: { max_budget: 25, budget_duration: '30d', rpm: 10, tpm: null },
    })
  })

  it('shows the display name read-only and hints that limits cannot be cleared', async () => {
    render(
      <GatewayModelModal
        editing={editing}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    )
    expect(await screen.findByLabelText('Display name')).toHaveAttribute(
      'readonly',
    )
    next()
    expect(screen.getByText(/but not cleared/i)).toBeInTheDocument()
  })

  it('refuses to save an edit without a model id instead of creating', async () => {
    render(
      <GatewayModelModal
        editing={{ ...editing, model_id: null }}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    )
    await screen.findByLabelText('Display name')
    next()
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }))
    expect(
      await screen.findByText('This model cannot be edited'),
    ).toBeInTheDocument()
    expect(api.create).not.toHaveBeenCalled()
    expect(api.update).not.toHaveBeenCalled()
  })
})
