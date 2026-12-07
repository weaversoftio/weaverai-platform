import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

const auth = vi.hoisted(() => ({
  value: {
    user: null as unknown,
    role: null as string | null,
    loading: false,
    authEnabled: false,
    handleAuth: vi.fn(),
  },
}))

vi.mock('./AuthContext', () => ({
  useAuth: () => auth.value,
  getUserManager: () => null,
}))
vi.mock('../pages/Auth/LoginPage', () => ({
  default: () => <div>login form</div>,
}))

import LoginRoute from './LoginRoute'

describe('LoginRoute', () => {
  const realLocation = window.location
  const replace = vi.fn()

  const setSearch = (search: string) =>
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...realLocation, search, replace },
    })

  beforeEach(() => {
    replace.mockClear()
    auth.value.handleAuth = vi.fn()
    sessionStorage.clear()
    localStorage.clear()
    setSearch('')
  })
  afterEach(() => {
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: realLocation,
    })
  })

  it('shows the login form when signed out and does not navigate away', () => {
    auth.value = { ...auth.value, user: null, role: null }
    render(<LoginRoute />)
    expect(screen.getByText('login form')).toBeInTheDocument()
    expect(replace).not.toHaveBeenCalled()
  })

  it('sends a signed-in user straight into the app (v2 by default)', () => {
    auth.value = { ...auth.value, user: { username: 'admin' }, role: 'admin' }
    render(<LoginRoute />)
    expect(screen.queryByText('login form')).not.toBeInTheDocument()
    expect(replace).toHaveBeenCalledWith('/v2/')
  })
})
