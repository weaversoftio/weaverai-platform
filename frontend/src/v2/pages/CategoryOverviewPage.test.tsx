import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import CategoryOverviewPage from './CategoryOverviewPage'

const api = vi.hoisted(() => ({
  categories: vi.fn(),
  components: vi.fn(),
  health: vi.fn(),
}))

vi.mock('@/services/api', () => ({
  getCatalogCategories: api.categories,
  getComponents: api.components,
  getComponentsHealth: api.health,
}))
vi.mock('@/pages/Categories/Mcp/McpCatalogList', () => ({
  default: () => <div>MCP LIST</div>,
}))
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: true }),
}))

const comp = (name: string, extra = {}) => ({
  name,
  app_name: name.toUpperCase(),
  category: 'custom',
  description: `${name} description`,
  status: 'installed',
  ...extra,
})
const h = (level: string, ready: number, total: number) => ({
  ready,
  total,
  failing: level === 'red' ? 1 : 0,
  level,
  namespace: 'apps',
})

const renderAt = (path = '/categories/custom/overview') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="categories/:category/overview"
          element={<CategoryOverviewPage />}
        />
      </Routes>
    </MemoryRouter>,
  )

describe('CategoryOverviewPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    localStorage.clear()
    api.categories.mockResolvedValue([
      { key: 'custom', title: 'Custom Apps', description: 'Apps scaffolded and deployed by app-pilot-mcp.' },
      { key: 'chat', title: 'Chat' },
    ])
  })

  it('shows title, summary and app cards with health, problems first', async () => {
    api.components.mockResolvedValue([
      comp('good'),
      comp('bad'),
      comp('ghost', { status: 'available' }),
      comp('elsewhere', { category: 'chat' }),
    ])
    api.health.mockResolvedValue({
      good: h('green', 1, 1),
      bad: h('red', 0, 1),
    })
    renderAt()
    expect(
      await screen.findByRole('heading', { name: 'Custom Apps Overview' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Apps scaffolded and deployed by app-pilot-mcp.')).toBeInTheDocument()
    expect(
      await screen.findByText('1/2 healthy · 1 not installed'),
    ).toBeInTheDocument()

    const names = screen
      .getAllByRole('heading', { level: 3 })
      .map((n) => n.textContent)
    expect(names).toEqual(['BAD', 'GOOD', 'GHOST']) // red, green, then not installed; other category excluded
    expect(screen.getByText('good description')).toBeInTheDocument()
    expect(screen.getByText('Failing')).toBeInTheDocument()
    expect(screen.getByText('Not installed')).toBeInTheDocument()
    expect(api.health).toHaveBeenCalledWith(['bad', 'good']) // installed apps only
    expect(api.components).toHaveBeenCalledWith({ category: 'custom' })
  })

  it('links installed apps to their page and others to Manage', async () => {
    api.components.mockResolvedValue([
      comp('good'),
      comp('ghost', { status: 'available' }),
    ])
    api.health.mockResolvedValue({ good: h('green', 1, 1) })
    renderAt()
    expect(
      await screen.findByRole('link', { name: /open good details/i }),
    ).toHaveAttribute('href', '/categories/custom/good')
    expect(
      screen.getByRole('link', { name: /open ghost details/i }),
    ).toHaveAttribute('href', '/categories/custom/ghost/app')
    expect(screen.getByRole('link', { name: /manage good/i })).toHaveAttribute(
      'href',
      '/categories/custom/good/app',
    )
  })

  it('shows skeleton cards while components load', async () => {
    api.components.mockReturnValue(new Promise(() => {}))
    renderAt()
    const loading = await screen.findByRole('status', { name: /loading apps/i })
    expect(loading.querySelectorAll('.v2-skeleton').length).toBeGreaterThan(4)
  })

  it('handles unknown category, empty category and load errors', async () => {
    api.components.mockResolvedValue([])
    renderAt('/categories/nope/overview')
    expect(await screen.findByText('Unknown category.')).toBeInTheDocument()
  })

  it('shows an empty state for a category with no components', async () => {
    api.components.mockResolvedValue([comp('x', { category: 'chat' })])
    renderAt()
    expect(await screen.findByText('No components found.')).toBeInTheDocument()
    expect(api.health).not.toHaveBeenCalled()
  })

  it('shows the error but keeps the page when components fail to load', async () => {
    api.components.mockRejectedValue(new Error('boom'))
    renderAt()
    expect(await screen.findByText('boom')).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { name: 'Custom Apps Overview' }),
    ).toBeInTheDocument()
  })

  it('delegates the mcp category to the MCP list', async () => {
    api.categories.mockResolvedValue([{ key: 'mcp', title: 'MCP' }])
    api.components.mockResolvedValue([])
    renderAt('/categories/mcp/overview')
    expect(await screen.findByText('MCP LIST')).toBeInTheDocument()
  })

  it('refresh reloads components and health', async () => {
    api.components.mockResolvedValue([comp('good')])
    api.health.mockResolvedValue({ good: h('green', 1, 1) })
    renderAt()
    await screen.findByText('1/1 healthy')
    const before = api.components.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: /refresh/i }))
    await waitFor(() =>
      expect(api.components.mock.calls.length).toBeGreaterThan(before),
    )
  })
})
