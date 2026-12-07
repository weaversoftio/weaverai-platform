import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { within } from '@testing-library/react'
import { switchLanguage } from '@/i18n'
import { MemoryRouter } from 'react-router-dom'
import TopBar from './TopBar'

const h = vi.hoisted(() => ({
  search: true,
  open: vi.fn(),
  confirm: vi.fn(),
  logout: vi.fn(),
  role: 'admin' as 'admin' | 'viewer',
}))

vi.mock('../../services/api', () => ({
  getCurrentCluster: () => Promise.resolve({ name: 'Demo' }),
}))
vi.mock('./UiLinkContext', () => ({
  useUiLink: () => ({ externalUiUrl: null }),
}))
vi.mock('../../auth/AuthContext', () => ({
  useAuth: () => ({
    logout: h.logout,
    user: { username: 'admin' },
    isAdmin: h.role === 'admin',
    isViewer: h.role === 'viewer',
  }),
}))
vi.mock('../../contexts/FeaturesContext', () => ({
  useFeatures: () => ({
    platformVersion: '',
    globalSearchEnabled: h.search,
  }),
}))
vi.mock('../ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => h.confirm,
}))
vi.mock('../../contexts/GlobalSearchContext', () => ({
  useGlobalSearch: () => ({ open: h.open }),
}))
vi.mock('../../contexts/ThemeContext', () => ({
  useTheme: () => ({ mode: 'system', cycleMode: vi.fn() }),
}))
vi.mock('../Attention/AttentionBell', () => ({
  default: () => <span data-testid="bell" />,
}))

const original = window.location
const at = (pathname: string) =>
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { pathname, search: '', hash: '', assign: vi.fn() },
  })

const renderBar = () =>
  render(
    <MemoryRouter>
      <TopBar />
    </MemoryRouter>,
  )

describe('TopBar', () => {
  beforeEach(() => {
    h.search = true
    h.open.mockReset()
    h.confirm.mockReset()
    h.logout.mockReset()
    h.role = 'admin'
  })
  afterEach(() => {
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: original,
    })
  })

  it('v2: draws the banner art and a search box instead of the search icon', () => {
    at('/v2/cluster/overview')
    const { container } = renderBar()
    const art = container.querySelector('.topbar-art')!
    expect(art).not.toBeNull()
    expect(art.getAttribute('aria-hidden')).toBe('true')
    expect(screen.getByRole('button', { name: /^search/i })).toHaveTextContent(
      'Search apps, pods, models, skills…',
    )
    expect(screen.queryByTitle(/search \(ctrl/i)).toBeNull()
  })

  it('v1: keeps the plain bar with the search icon', () => {
    at('/cluster/overview')
    const { container } = renderBar()
    expect(container.querySelector('.topbar-art')).toBeNull()
    expect(screen.queryByText('Search apps, pods, models, skills…')).toBeNull()
    expect(screen.getByTitle(/search \(ctrl/i)).toBeInTheDocument()
  })

  it('v2 with global search switched off: no search box and no search icon', () => {
    at('/v2/')
    h.search = false
    renderBar()
    expect(screen.queryByText('Search apps, pods, models, skills…')).toBeNull()
    expect(screen.queryByTitle(/search \(ctrl/i)).toBeNull()
  })

  it('returns focus to the avatar button when the feedback dialog closes', () => {
    renderBar()
    fireEvent.click(screen.getByRole('button', { name: /account menu/i }))
    fireEvent.click(screen.getByRole('menuitem', { name: /send feedback/i }))
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: /account menu/i })).toHaveFocus()
  })

  it('puts the language switcher where the cluster pill used to be, and no pill', async () => {
    const { container } = renderBar()
    // let the (mocked) cluster fetch resolve: the pill must still not appear
    await act(async () => {
      await Promise.resolve()
    })
    expect(container.querySelector('.cluster-indicator')).toBeNull()
    expect(screen.queryByText('Demo')).toBeNull()
    const group = screen.getByRole('group', { name: 'Language' })
    expect(within(group).getByRole('button', { name: 'EN' })).toBeVisible()
    expect(within(group).getByRole('button', { name: 'עב' })).toBeVisible()
    expect(container.querySelector('.topbar-lang')).toBe(group)
    expect(group.nextElementSibling).toBe(screen.getByTestId('bell'))
  })

  it('switching to Hebrew translates the bar titles while the page stays en/ltr', async () => {
    at('/cluster/overview')
    render(
      <MemoryRouter>
        <TopBar />
        <main />
      </MemoryRouter>,
    )
    expect(screen.getByTitle('Search (Ctrl/Cmd+F)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'עב' }))
    expect(await screen.findByTitle('חיפוש (Ctrl/Cmd+F)')).toBeInTheDocument()
    expect(screen.queryByTitle('Search (Ctrl/Cmd+F)')).toBeNull()
    expect(document.documentElement).not.toHaveAttribute('dir', 'rtl')
    expect(screen.getByRole('main').closest('[dir="rtl"]')).toBeNull()
  })

  it('in Hebrew the logout confirm is Hebrew and carries the scope', async () => {
    await act(async () => {
      await switchLanguage('he')
    })
    h.confirm.mockResolvedValue(false)
    renderBar()
    fireEvent.click(screen.getByRole('button', { name: /תפריט חשבון/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'יציאה' }))
    expect(h.confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'לצאת מהמערכת?',
        cancelLabel: 'ביטול',
        confirmLabel: 'יציאה',
        dir: 'rtl',
        lang: 'he',
      }),
    )
  })

  it('in English the logout confirm text is unchanged', async () => {
    h.confirm.mockResolvedValue(false)
    renderBar()
    fireEvent.click(screen.getByRole('button', { name: /account menu/i }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Log out' }))
    expect(h.confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Log out?',
        confirmLabel: 'Log out',
        cancelLabel: 'Cancel',
        dir: 'ltr',
        lang: 'en',
      }),
    )
  })

  it('shows Management to an admin', () => {
    renderBar()
    fireEvent.click(screen.getByRole('button', { name: /account menu/i }))
    expect(
      screen.getByRole('menuitem', { name: /management/i }),
    ).toBeInTheDocument()
  })

  it('never shows Management to a viewer', () => {
    h.role = 'viewer'
    renderBar()
    fireEvent.click(screen.getByRole('button', { name: /account menu/i }))
    expect(screen.queryByRole('menuitem', { name: /management/i })).toBeNull()
  })
})
