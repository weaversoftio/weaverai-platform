import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { AppHealth } from '@/services/api'
import AppCard from './AppCard'

const route = vi.hoisted(() => vi.fn())
const auth = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('@/services/api', async (orig) => ({
  ...(await orig<typeof import('@/services/api')>()),
  ensureComponentHttpRoute: route,
}))
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: auth.isAdmin }),
}))

beforeEach(() => {
  auth.isAdmin = true
})

const app = {
  name: 'acmeops',
  app_name: 'acmeops',
  category: 'custom',
  status: 'installed',
  logo: 'logos/x.svg',
}
const health = (level: AppHealth['level'], ready = 1, total = 1) =>
  ({ ready, total, failing: 0, level, namespace: 'apps' }) as AppHealth

const renderCard = (
  props: Partial<React.ComponentProps<typeof AppCard>> = {},
) =>
  render(
    <MemoryRouter>
      <AppCard
        app={app}
        health={health('green')}
        vaultwardenUrl=""
        {...props}
      />
    </MemoryRouter>,
  )

describe('AppCard', () => {
  beforeEach(() => {
    auth.isAdmin = true
  })

  it('has no trend curve and keeps its logo', () => {
    const { container } = renderCard()
    expect(container.querySelector('svg.v2-spark')).toBeNull()
    expect(container.querySelector('.v2-ov-app-logo')).not.toBeNull()
  })
})

describe('AppCard compact', () => {
  it('drops the logo tile', () => {
    const { container } = renderCard({ compact: true })
    expect(container.querySelector('.v2-ov-app-logo')).toBeNull()
    expect(container.querySelector('article')!.className).toContain(
      'v2-ov-app-compact',
    )
  })
})

describe('AppCard open button', () => {
  beforeEach(() => route.mockReset())

  it('is shown for an installed app with a UI and opens its URL in a new tab', async () => {
    route.mockResolvedValue({ url: 'https://acmeops.example.test/' })
    const tab = { opener: 1, location: { href: '' }, close: vi.fn() }
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as never)
    renderCard({ app: { ...app, has_ui: true } })
    fireEvent.click(screen.getByRole('button', { name: 'Open acmeops' }))
    await waitFor(() =>
      expect(tab.location.href).toContain('acmeops.example.test'),
    )
    expect(route).toHaveBeenCalledWith('acmeops')
    open.mockRestore()
  })

  it('closes the blank tab when no URL comes back', async () => {
    route.mockResolvedValue({ url: null })
    const tab = { opener: 1, location: { href: '' }, close: vi.fn() }
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as never)
    renderCard({ app: { ...app, has_ui: true } })
    fireEvent.click(screen.getByRole('button', { name: 'Open acmeops' }))
    await waitFor(() => expect(tab.close).toHaveBeenCalled())
    open.mockRestore()
  })

  it('is absent without a UI or when not installed', () => {
    renderCard()
    expect(screen.queryByRole('button', { name: /^Open / })).toBeNull()
    renderCard({ app: { ...app, has_ui: true }, installed: false })
    expect(screen.queryByRole('button', { name: /^Open / })).toBeNull()
  })
})
