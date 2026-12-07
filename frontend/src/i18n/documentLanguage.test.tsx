import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

vi.mock('../services/authApi', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  getAuthConfig: vi.fn(),
  startSsoLogin: vi.fn(),
}))

import LoginPage from '@/pages/Auth/LoginPage'
import { getAuthConfig } from '../services/authApi'

const html = () => document.documentElement

beforeEach(() => {
  html().lang = 'en'
  html().dir = 'ltr'
  vi.mocked(getAuthConfig).mockResolvedValue({
    sso_enabled: false,
    local_login_enabled: true,
  } as never)
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({}),
    }),
  )
})
afterEach(() => vi.unstubAllGlobals())

describe('<html lang dir> only follows translated surfaces', () => {
  it('stays en/ltr for the app shell even when Hebrew is stored', async () => {
    localStorage.setItem('waip_lang', 'he')
    vi.resetModules()
    const fresh = await import('./i18n')
    await fresh.initI18n()
    expect(fresh.i18n.language).toBe('he')
    render(<div>shell</div>)
    expect(html().lang).toBe('en')
    expect(html().dir).toBe('ltr')
  })

  it('LoginPage sets rtl after picking Hebrew and restores ltr on unmount', async () => {
    const user = userEvent.setup()
    const { unmount } = render(<LoginPage />)
    await user.click(await screen.findByRole('button', { name: 'עב' }))
    expect(await screen.findByLabelText('שם משתמש')).toBeInTheDocument()
    expect(html().dir).toBe('rtl')
    unmount()
    expect(html().lang).toBe('en')
    expect(html().dir).toBe('ltr')
  })
})
