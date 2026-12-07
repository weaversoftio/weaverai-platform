import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import ManagementFeedback from './ManagementFeedback'
import * as api from '../../services/api'

vi.mock('../../services/api', () => ({
  listFeedback: vi.fn(),
  setFeedbackStatus: vi.fn(),
}))
const mocked = vi.mocked(api)

const item = {
  id: 7,
  type: 'bug' as const,
  message: 'It broke',
  username: 'alice',
  role: 'admin',
  reply_email: 'ada@example.com',
  context: { page: '/v2/apps', version: '1.2.3', browser: 'Firefox' },
  status: 'new' as const,
  email_sent: false,
  created_at: '2026-10-14T10:00:00',
}

beforeEach(() => {
  vi.resetAllMocks()
  mocked.listFeedback.mockResolvedValue([item])
})

describe('ManagementFeedback', () => {
  it('lists feedback', async () => {
    render(<ManagementFeedback />)
    expect(await screen.findByText('It broke')).toBeInTheDocument()
    expect(screen.getByText(/alice/)).toBeInTheDocument()
  })

  it('changes the status', async () => {
    mocked.setFeedbackStatus.mockResolvedValue({ ...item, status: 'replied' })
    render(<ManagementFeedback />)
    const select = await screen.findByLabelText(/status for 7/i)
    fireEvent.change(select, { target: { value: 'replied' } })
    await waitFor(() =>
      expect(mocked.setFeedbackStatus).toHaveBeenCalledWith(7, 'replied'),
    )
    await waitFor(() => expect(select).toHaveValue('replied'))
  })

  it('shows an empty state and a load error', async () => {
    mocked.listFeedback.mockResolvedValueOnce([])
    const { unmount } = render(<ManagementFeedback />)
    expect(await screen.findByText(/no feedback yet/i)).toBeInTheDocument()
    unmount()
    mocked.listFeedback.mockRejectedValueOnce(new Error('boom'))
    render(<ManagementFeedback />)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('shows page, version, browser and the role', async () => {
    render(<ManagementFeedback />)
    expect(await screen.findByText(/\/v2\/apps/)).toBeInTheDocument()
    expect(screen.getByText(/1\.2\.3/)).toBeInTheDocument()
    expect(screen.getByText(/Firefox/)).toBeInTheDocument()
    expect(screen.getByText(/alice/)).toHaveTextContent('alice · admin')
  })

  it('shows no context hints when the context is null', async () => {
    mocked.listFeedback.mockResolvedValue([{ ...item, context: null }])
    render(<ManagementFeedback />)
    await screen.findByText('It broke')
    expect(screen.queryByText(/Firefox/)).not.toBeInTheDocument()
    expect(screen.queryByText(/1\.2\.3/)).not.toBeInTheDocument()
    expect(screen.queryByText(/\/v2\/apps/)).not.toBeInTheDocument()
  })

  it('shows an error on a failed status change and clears it on success', async () => {
    mocked.setFeedbackStatus.mockRejectedValueOnce(new Error('bad'))
    render(<ManagementFeedback />)
    const select = await screen.findByLabelText(/status for 7/i)
    fireEvent.change(select, { target: { value: 'closed' } })
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await waitFor(() => expect(select).not.toBeDisabled())
    expect(select).toHaveValue('new')
    mocked.setFeedbackStatus.mockResolvedValueOnce({
      ...item,
      status: 'replied',
    })
    fireEvent.change(select, { target: { value: 'replied' } })
    await waitFor(() => expect(select).toHaveValue('replied'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('disables the status select while its request is in flight', async () => {
    let resolve: (v: api.FeedbackItem) => void = () => {}
    mocked.setFeedbackStatus.mockReturnValue(
      new Promise((r) => {
        resolve = r
      }),
    )
    render(<ManagementFeedback />)
    const select = await screen.findByLabelText(/status for 7/i)
    fireEvent.change(select, { target: { value: 'closed' } })
    await waitFor(() => expect(select).toBeDisabled())
    resolve({ ...item, status: 'closed' })
    await waitFor(() => expect(select).not.toBeDisabled())
  })

  it('has no Reply link or Actions column and shows dd/mm/yyyy', async () => {
    render(<ManagementFeedback />)
    await screen.findByText('It broke')
    expect(screen.queryByRole('link', { name: /reply/i })).toBeNull()
    expect(screen.queryByText('Actions')).toBeNull()
    expect(screen.getByText('14/10/2026')).toBeInTheDocument()
  })

  it('shows 10 per page and pages through the rest', async () => {
    mocked.listFeedback.mockResolvedValue(
      Array.from({ length: 23 }, (_, n) => ({
        ...item,
        id: n + 1,
        message: `msg ${n + 1}`,
      })),
    )
    render(<ManagementFeedback />)
    await screen.findByText('msg 1')
    expect(screen.getAllByRole('row')).toHaveLength(11)
    expect(screen.getByText('1–10 of 23')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText('msg 11')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getAllByRole('row')).toHaveLength(4)
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  })

  it('filters by type, status and date range, and clears the filters', async () => {
    mocked.listFeedback.mockResolvedValue([
      { ...item, id: 1, message: 'a bug', type: 'bug', status: 'new' },
      {
        ...item,
        id: 2,
        message: 'an idea',
        type: 'idea',
        status: 'closed',
        created_at: '2026-09-01T10:00:00',
      },
    ])
    render(<ManagementFeedback />)
    await screen.findByText('a bug')
    fireEvent.change(screen.getByLabelText('Type'), {
      target: { value: 'idea' },
    })
    expect(screen.queryByText('a bug')).toBeNull()
    expect(screen.getByText('an idea')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('Status'), {
      target: { value: 'new' },
    })
    expect(screen.queryByText('an idea')).toBeNull()
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('From'), {
      target: { value: '2026-10-01' },
    })
    expect(screen.queryByText('an idea')).toBeNull()
    expect(screen.getByText('a bug')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('To'), {
      target: { value: '2026-09-30' },
    })
    expect(screen.getByText(/no feedback matches/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(screen.getByText('a bug')).toBeInTheDocument()
    expect(screen.getByText('an idea')).toBeInTheDocument()
  })
})
