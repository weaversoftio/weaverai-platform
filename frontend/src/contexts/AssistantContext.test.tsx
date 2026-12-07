import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, act } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { AppConfig } from '@/types/domain'
import { FeaturesProvider } from './FeaturesContext'
import { AssistantProvider, useAssistant } from './AssistantContext'

const mockListConversations = vi.fn()
const mockCreateConversation = vi.fn()
const mockDeleteConversation = vi.fn()
const mockGetConversation = vi.fn()
const mockPostMessage = vi.fn()

vi.mock('@/services/api', () => ({
  listConversations: (...a: unknown[]) => mockListConversations(...a),
  createConversation: (...a: unknown[]) => mockCreateConversation(...a),
  deleteConversation: (...a: unknown[]) => mockDeleteConversation(...a),
  // AssistantBubble/AssistantPanel render as a side effect of this
  // provider once `enabled && isOpen` — stub out the calls they may make so
  // this context-focused test doesn't need to exercise panel internals.
  getConversation: (...a: unknown[]) => mockGetConversation(...a),
  postMessage: (...a: unknown[]) => mockPostMessage(...a),
  approveAction: vi.fn(),
  rejectAction: vi.fn(),
  subscribeToConversation: vi.fn(() => ({ close: vi.fn() })),
}))

let mockIsAdmin = true
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

function Probe() {
  const {
    isOpen,
    open,
    toggle,
    enabled,
    conversations,
    askAssistant,
    activeConversationId,
  } = useAssistant()
  return (
    <div>
      <span data-testid="enabled">{String(enabled)}</span>
      <span data-testid="isOpen">{String(isOpen)}</span>
      <span data-testid="count">{conversations.length}</span>
      <span data-testid="active">{String(activeConversationId)}</span>
      <button onClick={open}>open</button>
      <button onClick={toggle}>toggle</button>
      <button onClick={() => askAssistant('Why is X stuck?')}>ask</button>
    </div>
  )
}

function renderWith(config: Partial<AppConfig>) {
  return render(
    // AssistantPanel (rendered as a side effect of AssistantProvider once
    // enabled+open) navigates to the settings page via useNavigate() from
    // its gear icon, which requires a Router ancestor even though no test
    // here actually clicks that icon.
    <MemoryRouter>
      <FeaturesProvider
        config={{ backup_enabled: false, ...config } as AppConfig}
      >
        <AssistantProvider>
          <Probe />
        </AssistantProvider>
      </FeaturesProvider>
    </MemoryRouter>,
  )
}

describe('AssistantContext', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockIsAdmin = true
    mockListConversations.mockResolvedValue([])
    mockGetConversation.mockResolvedValue({
      conversation: {
        id: 1,
        user_id: 'u1',
        title: null,
        created_at: '',
        updated_at: '',
      },
      messages: [],
      actions: [],
    })
  })

  it('is disabled and a no-op when the feature flag is off, even for an admin', async () => {
    renderWith({ assistant_enabled: false })

    expect(screen.getByTestId('enabled').textContent).toBe('false')
    expect(screen.getByTestId('isOpen').textContent).toBe('false')

    await act(async () => {
      screen.getByText('open').click()
    })

    expect(screen.getByTestId('isOpen').textContent).toBe('false')
    expect(mockListConversations).not.toHaveBeenCalled()
    // No launcher rendered for a non-admin-gated-off state.
    expect(
      screen.queryByRole('button', { name: /open platform assistant/i }),
    ).not.toBeInTheDocument()
  })

  it('is disabled and a no-op when the flag is on but the user is a viewer', async () => {
    mockIsAdmin = false
    renderWith({ assistant_enabled: true })

    expect(screen.getByTestId('enabled').textContent).toBe('false')

    await act(async () => {
      screen.getByText('toggle').click()
    })

    expect(screen.getByTestId('isOpen').textContent).toBe('false')
    expect(mockListConversations).not.toHaveBeenCalled()
  })

  it('enables and fetches conversations once opened when flag+admin are both true', async () => {
    mockListConversations.mockResolvedValue([
      { id: 1, user_id: 'u1', title: 'Hi', created_at: '', updated_at: '' },
    ])
    renderWith({ assistant_enabled: true })

    expect(screen.getByTestId('enabled').textContent).toBe('true')
    expect(mockListConversations).not.toHaveBeenCalled()

    await act(async () => {
      screen.getByText('open').click()
    })

    expect(screen.getByTestId('isOpen').textContent).toBe('true')
    await waitFor(() => expect(mockListConversations).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(screen.getByTestId('count').textContent).toBe('1'),
    )
  })

  describe('askAssistant', () => {
    const conv = (id: number) => ({
      id,
      user_id: 'u1',
      title: null,
      created_at: '',
      updated_at: '',
    })
    const posted = (id: number, content: string) => ({
      id: 100 + id,
      conversation_id: id,
      role: 'user',
      content,
      created_at: '',
    })

    it('opens the panel and posts the question into a brand-new conversation', async () => {
      mockCreateConversation.mockResolvedValue(conv(7))
      mockPostMessage.mockImplementation(async (id: number, content: string) =>
        posted(id, content),
      )
      renderWith({ assistant_enabled: true })

      await act(async () => {
        screen.getByText('ask').click()
      })

      expect(screen.getByTestId('isOpen').textContent).toBe('true')
      await waitFor(() =>
        expect(mockPostMessage).toHaveBeenCalledWith(7, 'Why is X stuck?'),
      )
      expect(mockCreateConversation).toHaveBeenCalledTimes(1)
    })

    it('does not reuse the conversation that is already active', async () => {
      mockListConversations.mockResolvedValue([conv(1)])
      mockCreateConversation.mockResolvedValue(conv(8))
      mockPostMessage.mockImplementation(async (id: number, content: string) =>
        posted(id, content),
      )
      renderWith({ assistant_enabled: true })
      await act(async () => {
        screen.getByText('open').click()
      })
      await waitFor(() =>
        expect(screen.getByTestId('count').textContent).toBe('1'),
      )

      await act(async () => {
        screen.getByText('ask').click()
      })

      await waitFor(() =>
        expect(mockPostMessage).toHaveBeenCalledWith(8, 'Why is X stuck?'),
      )
      expect(mockPostMessage).not.toHaveBeenCalledWith(1, expect.anything())
    })

    it('keeps the new conversation when the conversation list arrives late', async () => {
      let resolveList!: (v: unknown) => void
      mockListConversations.mockReturnValue(
        new Promise((r) => (resolveList = r)),
      )
      mockCreateConversation.mockResolvedValue(conv(7))
      mockPostMessage.mockImplementation(async (id: number, content: string) =>
        posted(id, content),
      )
      renderWith({ assistant_enabled: true })

      await act(async () => {
        screen.getByText('ask').click()
      })
      await waitFor(() =>
        expect(mockPostMessage).toHaveBeenCalledWith(7, 'Why is X stuck?'),
      )
      expect(screen.getByTestId('active').textContent).toBe('7')

      // the list was requested before the new conversation existed
      await act(async () => {
        resolveList([conv(1)])
      })
      expect(screen.getByTestId('active').textContent).toBe('7')
      expect(screen.getByTestId('count').textContent).toBe('2')
    })

    it('sends the question only once', async () => {
      mockCreateConversation.mockResolvedValue(conv(9))
      mockPostMessage.mockImplementation(async (id: number, content: string) =>
        posted(id, content),
      )
      renderWith({ assistant_enabled: true })
      await act(async () => {
        screen.getByText('ask').click()
      })
      await waitFor(() => expect(mockPostMessage).toHaveBeenCalled())
      await act(async () => {
        await new Promise((r) => setTimeout(r, 50))
      })
      expect(mockPostMessage).toHaveBeenCalledTimes(1)
    })

    it('is a no-op when the assistant is disabled', async () => {
      renderWith({ assistant_enabled: false })
      await act(async () => {
        screen.getByText('ask').click()
      })
      expect(screen.getByTestId('isOpen').textContent).toBe('false')
      expect(mockCreateConversation).not.toHaveBeenCalled()
      expect(mockPostMessage).not.toHaveBeenCalled()
    })
  })
})
