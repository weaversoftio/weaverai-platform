import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { GlobalSearchProvider, useGlobalSearch } from './GlobalSearchContext'

const features = vi.hoisted(() => ({ enabled: true }))
vi.mock('./FeaturesContext', () => ({
  useFeatures: () => ({ globalSearchEnabled: features.enabled }),
}))
vi.mock('../components/GlobalSearch/GlobalSearchOverlay', () => ({
  default: () => <div role="dialog" aria-label="Global search" />,
}))

function Opener() {
  const { open } = useGlobalSearch()
  return <button onClick={open}>open search</button>
}

const renderProvider = () =>
  render(
    <MemoryRouter>
      <GlobalSearchProvider>
        <Opener />
      </GlobalSearchProvider>
    </MemoryRouter>,
  )

const press = (key: string, mods: Partial<KeyboardEventInit> = {}) => {
  const ev = new KeyboardEvent('keydown', {
    key,
    bubbles: true,
    cancelable: true,
    ...mods,
  })
  act(() => {
    window.dispatchEvent(ev)
  })
  return ev
}

describe('GlobalSearchProvider', () => {
  beforeEach(() => {
    features.enabled = true
  })

  it('opens from the open() callback', () => {
    renderProvider()
    fireEvent.click(screen.getByText('open search'))
    expect(
      screen.getByRole('dialog', { name: 'Global search' }),
    ).toBeInTheDocument()
  })

  it('toggles with Ctrl+K and Cmd+K without letting the browser handle it', () => {
    renderProvider()
    const ev = press('k', { ctrlKey: true })
    expect(ev.defaultPrevented).toBe(true)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    press('K', { metaKey: true })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('still toggles with Ctrl+F', () => {
    renderProvider()
    press('f', { ctrlKey: true })
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('ignores a plain k and other modifier-less keys', () => {
    renderProvider()
    press('k')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('does nothing when global search is switched off', () => {
    features.enabled = false
    renderProvider()
    const ev = press('k', { ctrlKey: true })
    expect(ev.defaultPrevented).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
