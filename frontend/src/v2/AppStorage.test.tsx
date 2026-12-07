import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import AppStorage from './AppStorage'
import { ConfirmProvider } from '@/components/ConfirmDialog/ConfirmDialog'

const api = vi.hoisted(() => ({ get: vi.fn(), del: vi.fn() }))

vi.mock('@/services/api', () => ({
  getAppVolumes: api.get,
  deleteVolume: api.del,
}))

const volume = (over = {}) => ({
  name: 'data-n8n-postgresql-0',
  namespace: 'platform',
  release: 'n8n',
  size: '10Gi',
  status: 'Bound',
  storage_class: 'mayastor',
  created_at: '2026-10-01T00:00:00+00:00',
  in_use_by: [],
  ...over,
})

const renderCard = () =>
  render(
    <ConfirmProvider>
      <AppStorage name="n8n" />
    </ConfirmProvider>,
  )

beforeEach(() => {
  vi.resetAllMocks()
  api.get.mockResolvedValue({
    app: 'n8n',
    release: 'n8n',
    namespace: 'platform',
    volumes: [volume(), volume({ name: 'data-n8n', in_use_by: ['n8n-0'] })],
  })
})

describe('AppStorage', () => {
  it('lists the volumes and disables Delete for one a pod mounts', async () => {
    renderCard()
    expect(await screen.findByText('data-n8n-postgresql-0')).toBeTruthy()
    expect(screen.getByText('n8n-0')).toBeTruthy()
    const rowOf = (name: string) =>
      screen.getByText(name).closest('tr') as HTMLElement
    const deleteIn = (name: string) =>
      within(rowOf(name)).getByRole('button', {
        name: 'Delete',
      }) as HTMLButtonElement
    expect(deleteIn('data-n8n').disabled).toBe(true)
    expect(deleteIn('data-n8n-postgresql-0').disabled).toBe(false)
  })

  it('deletes only after confirming, then reloads', async () => {
    api.del.mockResolvedValue(undefined)
    renderCard()
    await screen.findByText('data-n8n-postgresql-0')
    const row = screen
      .getByText('data-n8n-postgresql-0')
      .closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Delete' }))
    expect(api.del).not.toHaveBeenCalled()
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Delete volume',
      }),
    )
    await waitFor(() =>
      expect(api.del).toHaveBeenCalledWith('platform', 'data-n8n-postgresql-0'),
    )
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  })

  it('does nothing when the confirm is cancelled', async () => {
    renderCard()
    await screen.findByText('data-n8n-postgresql-0')
    const row = screen
      .getByText('data-n8n-postgresql-0')
      .closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Delete' }))
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Cancel',
      }),
    )
    expect(api.del).not.toHaveBeenCalled()
  })

  it('shows a delete error', async () => {
    api.del.mockRejectedValue(new Error('in use'))
    renderCard()
    await screen.findByText('data-n8n-postgresql-0')
    const row = screen
      .getByText('data-n8n-postgresql-0')
      .closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Delete' }))
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Delete volume',
      }),
    )
    expect(await screen.findByText(/in use/)).toBeTruthy()
  })

  it('shows empty and error states', async () => {
    api.get.mockResolvedValueOnce({
      app: 'n8n',
      release: 'n8n',
      namespace: 'platform',
      volumes: [],
    })
    const { unmount } = renderCard()
    expect(await screen.findByText(/No data volumes found/)).toBeTruthy()
    unmount()
    api.get.mockRejectedValueOnce(new Error('boom'))
    renderCard()
    expect(await screen.findByText('boom')).toBeTruthy()
  })
})
