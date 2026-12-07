import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import ManagementStorage from './ManagementStorage'
import { ConfirmProvider } from '../../components/ConfirmDialog/ConfirmDialog'

const api = vi.hoisted(() => ({ unused: vi.fn(), del: vi.fn() }))

vi.mock('../../services/api', () => ({
  getUnusedVolumes: api.unused,
  deleteVolume: api.del,
}))
vi.mock('@/services/api', () => ({
  getUnusedVolumes: api.unused,
  deleteVolume: api.del,
}))

const left = {
  name: 'data-old',
  namespace: 'platform',
  release: 'gone',
  size: '10Gi',
  status: 'Bound',
  storage_class: null,
  created_at: null,
  in_use_by: [],
}

const renderTab = () =>
  render(
    <ConfirmProvider>
      <ManagementStorage />
    </ConfirmProvider>,
  )

beforeEach(() => {
  vi.resetAllMocks()
  api.unused.mockResolvedValue([left])
})

describe('ManagementStorage', () => {
  it('lists unused volumes with their namespace and deletes after confirming', async () => {
    api.del.mockResolvedValue(undefined)
    renderTab()
    expect(await screen.findByText('data-old')).toBeTruthy()
    expect(screen.getByText('platform')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Delete volume',
      }),
    )
    await waitFor(() =>
      expect(api.del).toHaveBeenCalledWith('platform', 'data-old'),
    )
    await waitFor(() => expect(api.unused).toHaveBeenCalledTimes(2))
  })

  it('shows the empty state and a load error', async () => {
    api.unused.mockResolvedValueOnce([])
    const { unmount } = renderTab()
    expect(await screen.findByText('No unused volumes found.')).toBeTruthy()
    unmount()
    api.unused.mockRejectedValueOnce(new Error('boom'))
    renderTab()
    expect((await screen.findByRole('alert')).textContent).toContain('boom')
  })
})
