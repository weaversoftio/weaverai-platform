import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { AssistantAction } from '@/types/domain'
import ActionApprovalCard from './ActionApprovalCard'

const mockApproveAction = vi.fn()
const mockRejectAction = vi.fn()

vi.mock('@/services/api', () => ({
  approveAction: (...a: unknown[]) => mockApproveAction(...a),
  rejectAction: (...a: unknown[]) => mockRejectAction(...a),
}))

function makeAction(overrides: Partial<AssistantAction> = {}): AssistantAction {
  return {
    id: 1,
    message_id: 1,
    tool_name: 'restart_pod',
    arguments_json: JSON.stringify({ pod: 'weaverai-frontend-abc' }),
    status: 'pending',
    result_json: null,
    proposed_at: '2026-01-01T00:00:00Z',
    decided_at: null,
    executed_at: null,
    ...overrides,
  }
}

describe('ActionApprovalCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApproveAction.mockResolvedValue({})
    mockRejectAction.mockResolvedValue({})
  })

  it('shows Approve/Reject buttons for a pending action, and disables them immediately on click', async () => {
    render(<ActionApprovalCard action={makeAction()} />)

    const approveBtn = screen.getByRole('button', { name: /approve/i })
    const rejectBtn = screen.getByRole('button', { name: /reject/i })
    expect(approveBtn).toBeEnabled()
    expect(rejectBtn).toBeEnabled()

    await userEvent.click(approveBtn)

    expect(mockApproveAction).toHaveBeenCalledWith(1)
    // Optimistic disable — both buttons lock immediately on click.
    expect(screen.getByRole('button', { name: /approving/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /reject/i })).toBeDisabled()
  })

  it('calls rejectAction and disables buttons on reject click', async () => {
    render(<ActionApprovalCard action={makeAction()} />)

    await userEvent.click(screen.getByRole('button', { name: /reject/i }))

    expect(mockRejectAction).toHaveBeenCalledWith(1)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /rejecting/i })).toBeDisabled(),
    )
  })

  it('renders an Executed state with result_json for an executed action', () => {
    render(
      <ActionApprovalCard
        action={makeAction({
          status: 'executed',
          result_json: JSON.stringify({ ok: true }),
        })}
      />,
    )

    // "Executed" (label) is exact-case; the lowercase "executed" status
    // badge also matches a case-insensitive query, so assert the label text.
    expect(screen.getByText('Executed')).toBeInTheDocument()
    expect(screen.getByText(/"ok": true/)).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /approve/i }),
    ).not.toBeInTheDocument()
  })

  it('renders a plain Rejected state with no buttons', () => {
    render(<ActionApprovalCard action={makeAction({ status: 'rejected' })} />)

    expect(screen.getByText('Rejected')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /approve/i }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /reject/i }),
    ).not.toBeInTheDocument()
  })

  it('renders a Failed state showing the error result', () => {
    render(
      <ActionApprovalCard
        action={makeAction({
          status: 'failed',
          result_json: JSON.stringify({ error: 'boom' }),
        })}
      />,
    )

    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText(/"error": "boom"/)).toBeInTheDocument()
  })
})
