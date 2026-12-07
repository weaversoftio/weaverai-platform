import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { switchLanguage } from '@/i18n'
import UiVersionSwitch from './UiVersionSwitch'

const original = window.location
const assign = vi.fn()

const at = (pathname: string, search = '', hash = '') => {
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { pathname, search, hash, assign },
  })
}

describe('UiVersionSwitch', () => {
  beforeEach(() => assign.mockReset())
  afterEach(() => {
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: original,
    })
  })

  it('marks V1 as current on the classic UI and switches to the same page in V2', () => {
    at('/categories/custom/acmeops', '?tab=pods', '#logs')
    render(<UiVersionSwitch />)
    expect(screen.getByRole('button', { name: 'V1' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByRole('button', { name: 'V2' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
    fireEvent.click(screen.getByRole('button', { name: 'V2' }))
    expect(assign).toHaveBeenCalledWith(
      '/v2/categories/custom/acmeops?tab=pods#logs',
    )
  })

  it('marks V2 as current under /v2 and switches back to V1', () => {
    at('/v2/cluster/overview')
    render(<UiVersionSwitch />)
    expect(screen.getByRole('button', { name: 'V2' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    fireEvent.click(screen.getByRole('button', { name: 'V1' }))
    expect(assign).toHaveBeenCalledWith('/cluster/overview')
  })

  it('does nothing when the current UI is clicked', () => {
    at('/v2/')
    render(<UiVersionSwitch />)
    fireEvent.click(screen.getByRole('button', { name: 'V2' }))
    expect(assign).not.toHaveBeenCalled()
  })

  it('remembers the chosen UI so V1 stays V1 on the next visit', () => {
    localStorage.clear()
    at('/v2/cluster/overview')
    render(<UiVersionSwitch />)
    fireEvent.click(screen.getByRole('button', { name: 'V1' }))
    expect(localStorage.getItem('weaverai_ui_pref')).toBe('v1')
    expect(assign).toHaveBeenCalledWith('/cluster/overview')
  })

  it('titles and group label are Hebrew after switching', async () => {
    at('/v2/cluster/overview')
    await act(async () => {
      await switchLanguage('he')
    })
    render(<UiVersionSwitch />)
    expect(screen.getByRole('group', { name: 'גרסת עיצוב' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'V1' })).toHaveAttribute(
      'title',
      'עיצוב קלאסי (V1)',
    )
    expect(screen.getByRole('button', { name: 'V2' })).toHaveAttribute(
      'title',
      'עיצוב חדש (V2)',
    )
  })
})
