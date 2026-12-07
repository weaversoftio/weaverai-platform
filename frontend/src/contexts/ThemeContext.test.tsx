import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, act } from '@testing-library/react'
import { ThemeProvider, useTheme } from './ThemeContext'

// jsdom has no matchMedia; install a controllable mock.
function mockMatchMedia(prefersDark: boolean) {
  const listeners = new Set<() => void>()
  const mql = {
    matches: prefersDark,
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_: string, cb: () => void) => listeners.add(cb),
    removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
    // helper to simulate an OS change
    _emit(next: boolean) {
      mql.matches = next
      listeners.forEach((cb) => cb())
    },
  }
  vi.stubGlobal('matchMedia', () => mql)
  return mql
}

function Probe() {
  const { mode, resolvedTheme, cycleMode } = useTheme()
  return (
    <div>
      <span data-testid="mode">{mode}</span>
      <span data-testid="resolved">{resolvedTheme}</span>
      <button onClick={cycleMode}>cycle</button>
    </div>
  )
}

describe('ThemeContext', () => {
  beforeEach(() => {
    localStorage.clear()
    document.documentElement.removeAttribute('data-theme')
  })

  it('defaults to system mode when storage empty', () => {
    mockMatchMedia(false)
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    expect(screen.getByTestId('mode').textContent).toBe('system')
    expect(screen.getByTestId('resolved').textContent).toBe('light')
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')
  })

  it('resolves system to dark when OS prefers dark', () => {
    mockMatchMedia(true)
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    expect(screen.getByTestId('resolved').textContent).toBe('dark')
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark')
  })

  it('cycles system -> light -> dark -> system and persists', () => {
    mockMatchMedia(false)
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    const btn = screen.getByText('cycle')
    act(() => btn.click())
    expect(screen.getByTestId('mode').textContent).toBe('light')
    expect(localStorage.getItem('weaverai_theme')).toBe('light')
    act(() => btn.click())
    expect(screen.getByTestId('mode').textContent).toBe('dark')
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark')
    act(() => btn.click())
    expect(screen.getByTestId('mode').textContent).toBe('system')
  })

  it('reads persisted explicit mode and ignores OS pref', () => {
    localStorage.setItem('weaverai_theme', 'light')
    mockMatchMedia(true) // OS dark, but explicit light wins
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    expect(screen.getByTestId('resolved').textContent).toBe('light')
  })

  it('follows live OS change only while in system mode', () => {
    const mql = mockMatchMedia(false)
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    expect(screen.getByTestId('resolved').textContent).toBe('light')
    act(() => mql._emit(true))
    expect(screen.getByTestId('resolved').textContent).toBe('dark')
  })
})
