import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { switchLanguage } from '@/i18n'

vi.mock('../../services/authApi', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  getAuthConfig: vi.fn(),
  startSsoLogin: vi.fn(),
}))

import LoginPage from './LoginPage'
import { getAuthConfig, startSsoLogin } from '../../services/authApi'

function renderLogin(onAuth?: (info?: Record<string, unknown>) => void) {
  return render(<LoginPage onAuth={onAuth} />)
}

describe('LoginPage SSO', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getAuthConfig).mockResolvedValue({
      sso_enabled: true,
      local_login_enabled: true,
    } as any)
    window.history.replaceState({}, '', '/login')
  })

  it('with Keycloak configured, redirects straight to SSO returning through /login', async () => {
    sessionStorage.removeItem('waip_sso_auto_redirect_at')
    renderLogin()
    await waitFor(() => expect(startSsoLogin).toHaveBeenCalledWith('/login'))
    expect(screen.queryByLabelText(/username/i)).not.toBeInTheDocument()
  })

  it('?local=1 keeps the local form and SSO button instead of redirecting', async () => {
    sessionStorage.removeItem('waip_sso_auto_redirect_at')
    window.history.replaceState({}, '', '/login?local=1')
    renderLogin()
    const btn = await screen.findByRole('button', { name: /sso/i })
    await userEvent.click(btn)
    expect(startSsoLogin).toHaveBeenCalledTimes(1)
    expect(startSsoLogin).toHaveBeenCalledWith('/login')
    expect(screen.getByLabelText(/username/i)).toBeInTheDocument()
  })

  it('does not auto-redirect again right after a recent attempt', async () => {
    sessionStorage.setItem('waip_sso_auto_redirect_at', String(Date.now()))
    renderLogin()
    await screen.findByRole('button', { name: /sso/i })
    expect(startSsoLogin).not.toHaveBeenCalled()
  })

  it('shows the login form in Hebrew with a right-to-left document', async () => {
    vi.mocked(getAuthConfig).mockResolvedValue({
      sso_enabled: false,
      local_login_enabled: true,
    } as never)
    renderLogin()
    await act(async () => {
      await switchLanguage('he')
    })
    expect(await screen.findByLabelText('שם משתמש')).toHaveAttribute(
      'dir',
      'ltr',
    )
    expect(screen.getByLabelText('סיסמה')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'כניסה מקומית' }),
    ).toBeInTheDocument()
    expect(screen.getByText('כניסה ל-WeaverAI')).toBeInTheDocument()
    expect(document.documentElement.dir).toBe('rtl')
    expect(document.title).toBe('כניסה ל-WeaverAI')
  })

  it('has a language switcher that flips back to English', async () => {
    vi.mocked(getAuthConfig).mockResolvedValue({
      sso_enabled: false,
      local_login_enabled: true,
    } as never)
    const user = userEvent.setup()
    renderLogin()
    await user.click(await screen.findByRole('button', { name: 'עב' }))
    expect(await screen.findByLabelText('שם משתמש')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'EN' }))
    expect(await screen.findByLabelText('Username')).toBeInTheDocument()
    expect(document.documentElement.dir).toBe('ltr')
  })
})
