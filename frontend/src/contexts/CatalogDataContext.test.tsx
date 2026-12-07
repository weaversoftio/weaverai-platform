import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { CatalogDataProvider, useCatalogData } from './CatalogDataContext'

const api = vi.hoisted(() => ({
  categories: vi.fn(),
  withUi: vi.fn(),
}))

vi.mock('@/services/api', () => ({
  getCatalogCategories: api.categories,
  getComponentsWithUI: api.withUi,
}))

const Probe = () => {
  const d = useCatalogData()
  return (
    <div data-testid="probe">
      {d.categories.map((c) => c.key).join(',')}|
      {d.componentsWithUI.map((c) => c.name).join(',')}|
      {String(d.categoriesLoaded)}|{String(d.componentsLoaded)}
    </div>
  )
}

const renderProbe = () =>
  render(
    <CatalogDataProvider>
      <Probe />
    </CatalogDataProvider>,
  )

describe('CatalogDataContext', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    localStorage.clear()
    api.categories.mockResolvedValue([{ key: 'custom', title: 'Custom Apps' }])
    api.withUi.mockResolvedValue([
      { name: 'acmeops', status: 'installed' },
      { name: 'gone', status: 'available', installation_state: null },
    ])
  })

  it('fetches once and exposes installed apps only', async () => {
    renderProbe()
    await waitFor(() =>
      expect(screen.getByTestId('probe').textContent).toBe(
        'custom|acmeops|true|true',
      ),
    )
    expect(api.categories).toHaveBeenCalledTimes(1)
    expect(api.withUi).toHaveBeenCalledTimes(1)
  })

  it('refreshes only the app list on installation-complete', async () => {
    renderProbe()
    await waitFor(() => expect(api.withUi).toHaveBeenCalledTimes(1))
    act(() => {
      window.dispatchEvent(new Event('installation-complete'))
    })
    await waitFor(() => expect(api.withUi).toHaveBeenCalledTimes(2))
    expect(api.categories).toHaveBeenCalledTimes(1)
  })

  it('keeps cached data when a refresh fails', async () => {
    localStorage.setItem(
      'waip_sidebar_cache:componentsWithUI',
      JSON.stringify([{ name: 'cached-app', status: 'installed' }]),
    )
    api.withUi.mockRejectedValue(new Error('boom'))
    renderProbe()
    await waitFor(() =>
      expect(screen.getByTestId('probe').textContent).toContain('cached-app'),
    )
    expect(screen.getByTestId('probe').textContent).toMatch(/\|true$/)
  })

  it('returns empty defaults outside a provider', () => {
    const Bare = () => <span>{useCatalogData().componentsWithUI.length}</span>
    render(<Bare />)
    expect(screen.getByText('0')).toBeTruthy()
  })
})
