import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import ManagementPage from './ManagementPage'

const h = vi.hoisted(() => ({
  role: 'admin' as 'admin' | 'viewer',
}))
const { stub } = vi.hoisted(() => ({
  stub: (id: string) => ({ default: () => <div data-testid={id} /> }),
}))

vi.mock('../../auth/AuthContext', () => ({
  useAuth: () => ({
    role: h.role,
    isAdmin: h.role === 'admin',
    isViewer: h.role === 'viewer',
  }),
}))
vi.mock('../../contexts/FeaturesContext', () => ({
  useFeatures: () => ({
    backupEnabled: false,
  }),
}))

vi.mock('./ComponentsFiles', () => stub('files'))
vi.mock('./ComponentsImages', () => stub('images'))
vi.mock('../Backups/Overview', () => stub('backups'))
vi.mock('../Backups/AppConfigs', () => stub('app-configs'))
vi.mock('./ManagementAppsBundle', () => stub('apps-bundle'))
vi.mock('./ManagementRegistries', () => stub('registries'))
vi.mock('./ManagementUsers', () => stub('users'))
vi.mock('./ManagementPlatformSettings', () => stub('platform'))
vi.mock('./ManagementStorage', () => stub('storage'))
vi.mock('./ManagementFeedback', () => stub('feedback'))
vi.mock('./ManagementSecurity', () => stub('security'))
vi.mock('../Cluster/Management', () => stub('cluster'))

const renderPage = (path = '/management') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ManagementPage />
    </MemoryRouter>,
  )

const tabNames = () =>
  Array.from(document.querySelectorAll('.mgmt-sub-tab')).map(
    (b) => b.textContent,
  )

beforeEach(() => {
  h.role = 'admin'
  localStorage.setItem('weaverai_role', 'admin')
})

const asRole = (role: typeof h.role) => {
  h.role = role
  localStorage.setItem('weaverai_role', role)
}

describe('ManagementPage tab gating', () => {
  it('admin gets every tab', () => {
    renderPage()
    expect(tabNames()).toContain('Users & Roles')
    expect(tabNames()).toContain('Inbox')
    fireEvent.click(screen.getByRole('button', { name: 'Inbox' }))
    expect(screen.getByTestId('feedback')).toBeTruthy()
  })

  it('admin gets the Security tab and it renders the SBOM page', () => {
    renderPage()
    expect(tabNames()).toContain('Security')
    fireEvent.click(screen.getByRole('button', { name: 'Security' }))
    expect(screen.getByTestId('security')).toBeTruthy()
  })

  it('deep-links to the Security tab via ?tab=security', () => {
    renderPage('/management?tab=security')
    expect(screen.getByTestId('security')).toBeTruthy()
  })

  it('viewer never sees the Security tab', () => {
    asRole('viewer')
    renderPage('/management?tab=security')
    expect(screen.queryByTestId('security')).toBeNull()
  })

  it('viewer gets the read-only stub', () => {
    asRole('viewer')
    renderPage()
    expect(screen.getByText(/Read-only mode/)).toBeTruthy()
    expect(tabNames()).toEqual([])
  })
})
