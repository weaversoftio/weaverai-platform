import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import HeaderSearch from './HeaderSearch'

const search = vi.hoisted(() => ({ open: vi.fn() }))
vi.mock('../../contexts/GlobalSearchContext', () => ({
  useGlobalSearch: () => ({ open: search.open }),
}))

const setPlatform = (p: string) =>
  Object.defineProperty(window.navigator, 'platform', {
    value: p,
    configurable: true,
  })

describe('HeaderSearch', () => {
  beforeEach(() => search.open.mockReset())
  afterEach(() => setPlatform('Linux x86_64'))

  it('looks like a search box and opens the global search when clicked', () => {
    render(<HeaderSearch />)
    const box = screen.getByRole('button', { name: /search/i })
    expect(box).toHaveTextContent('Search apps, pods, models, skills…')
    fireEvent.click(box)
    expect(search.open).toHaveBeenCalledTimes(1)
  })

  it('shows Ctrl K on Windows and Linux', () => {
    setPlatform('Linux x86_64')
    render(<HeaderSearch />)
    expect(screen.getByText('Ctrl K')).toBeInTheDocument()
  })

  it('shows ⌘K on a Mac', () => {
    setPlatform('MacIntel')
    render(<HeaderSearch />)
    expect(screen.getByText('⌘K')).toBeInTheDocument()
  })
})
