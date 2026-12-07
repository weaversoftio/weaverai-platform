import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import RailFlyoutItem from './RailFlyoutItem'
import { switchLanguage } from '@/i18n'

const links = [
  { to: '/categories/custom/overview', label: 'Overview' },
  { to: '/categories/custom/acmeops', label: 'acmeops' },
]

const renderItem = (path = '/') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <RailFlyoutItem
        sectionKey="custom"
        title="Custom Apps"
        path="/categories/custom/overview"
        active={false}
        links={links}
      />
    </MemoryRouter>,
  )

describe('RailFlyoutItem', () => {
  it('shows nothing until the icon is hovered', () => {
    renderItem()
    expect(screen.queryByText('acmeops')).toBeNull()
  })

  it('lists the section name and pages on hover', () => {
    renderItem()
    fireEvent.mouseEnter(screen.getByRole('button', { name: 'Custom Apps' }))
    expect(screen.getByText('acmeops')).toBeTruthy()
    expect(screen.getByText('Overview')).toBeTruthy()
  })

  it('opens on keyboard focus and closes on Escape', () => {
    renderItem()
    const icon = screen.getByRole('button', { name: 'Custom Apps' })
    fireEvent.focus(icon)
    expect(screen.getByText('acmeops')).toBeTruthy()
    fireEvent.keyDown(icon, { key: 'Escape' })
    expect(screen.queryByText('acmeops')).toBeNull()
  })

  it('closes after a page is picked', () => {
    renderItem()
    fireEvent.mouseEnter(screen.getByRole('button', { name: 'Custom Apps' }))
    fireEvent.click(screen.getByText('acmeops'))
    expect(screen.queryByText('acmeops')).toBeNull()
  })

  describe('placement', () => {
    const originalWidth = window.innerWidth
    afterEach(() => {
      vi.restoreAllMocks()
      window.innerWidth = originalWidth
    })

    const openPanel = () => {
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
        left: 944,
        right: 1000,
        top: 100,
        bottom: 130,
      } as DOMRect)
      window.innerWidth = 1000
      renderItem()
      fireEvent.mouseEnter(screen.getByRole('button', { name: 'Custom Apps' }))
      return screen.getByRole('group', { name: 'Custom Apps' })
    }

    it('opens to the right of the icon in English', () => {
      const panel = openPanel()
      expect(panel.style.left).toBe('1000px')
      expect(panel.style.right).toBe('')
    })

    it('opens to the left of the icon in Hebrew', async () => {
      await act(async () => {
        await switchLanguage('he')
      })
      const panel = openPanel()
      expect(panel.style.right).toBe('56px')
      expect(panel.style.left).toBe('')
      expect(panel.getAttribute('dir')).toBe('rtl')
    })
  })
})
