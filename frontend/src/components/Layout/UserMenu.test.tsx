import { describe, it, expect, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { switchLanguage } from '@/i18n'
import UserMenu from './UserMenu'
import { initialsOf } from './initials'

const theme = vi.hoisted(() => ({ cycleMode: vi.fn() }))
vi.mock('../../contexts/ThemeContext', () => ({
  useTheme: () => ({ mode: 'dark', cycleMode: theme.cycleMode }),
}))
vi.mock('./UiVersionSwitch', () => ({
  default: () => <span data-testid="ui-switch" />,
}))

const setup = (over: Partial<Parameters<typeof UserMenu>[0]> = {}) => {
  const props = {
    name: 'Alice Smith',
    email: 'alice@example.com',
    roleLabel: 'Admin',
    showManagement: true,
    hasUpdateBadge: false,
    onReleaseNotes: vi.fn(),
    onFeedback: vi.fn(),
    onManagement: vi.fn(),
    onLogout: vi.fn(),
    ...over,
  }
  render(<UserMenu {...props} />)
  return props
}

const openMenu = () =>
  fireEvent.click(screen.getByRole('button', { name: /account menu/i }))

describe('initialsOf', () => {
  it('uses two words, or two letters of a single word', () => {
    expect(initialsOf('Alice Smith')).toBe('AS')
    expect(initialsOf('admin')).toBe('AD')
    expect(initialsOf('alice@example.com')).toBe('AE')
    expect(initialsOf('  ')).toBe('?')
  })
})

describe('UserMenu', () => {
  it('shows initials and keeps the menu closed until clicked', () => {
    setup()
    expect(
      screen.getByRole('button', { name: /account menu/i }),
    ).toHaveTextContent('AS')
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('shows name, email and role when open', () => {
    setup()
    openMenu()
    expect(screen.getByText('alice@example.com')).toBeInTheDocument()
    expect(screen.getByText('Admin')).toBeInTheDocument()
    expect(screen.getByTestId('ui-switch')).toBeInTheDocument()
  })

  it('theme row cycles the mode and stays open', () => {
    setup()
    openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /theme/i }))
    expect(theme.cycleMode).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('menu')).toBeInTheDocument()
  })

  it('actions run once and close the menu', () => {
    const p = setup()
    openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /management/i }))
    expect(p.onManagement).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('menu')).toBeNull()
    openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /log out/i }))
    expect(p.onLogout).toHaveBeenCalledTimes(1)
    openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /what's new/i }))
    expect(p.onReleaseNotes).toHaveBeenCalledTimes(1)
  })

  it('hides Management for viewers and flags a new release', () => {
    setup({ showManagement: false, hasUpdateBadge: true })
    openMenu()
    expect(screen.queryByRole('menuitem', { name: /management/i })).toBeNull()
    expect(screen.getByText('New')).toBeInTheDocument()
  })

  it('closes on Escape and on an outside click', () => {
    setup()
    openMenu()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    openMenu()
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('Send feedback runs the callback and closes the menu', () => {
    const p = setup()
    openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /send feedback/i }))
    expect(p.onFeedback).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('in Hebrew the rows are Hebrew and there is no language row', async () => {
    await act(async () => {
      await switchLanguage('he')
    })
    setup()
    fireEvent.click(screen.getByRole('button', { name: /תפריט חשבון/ }))
    expect(screen.getByRole('menuitem', { name: 'שליחת משוב' })).toBeVisible()
    expect(screen.getByRole('menuitem', { name: 'יציאה' })).toBeVisible()
    const theme = screen.getByRole('menuitem', { name: /ערכת נושא/ })
    expect(theme).toHaveTextContent('כהה')
    expect(screen.getByText('עיצוב')).toBeVisible()
    expect(screen.queryByRole('group', { name: /language|שפה/i })).toBeNull()
    expect(screen.queryByText(/language|שפה/i)).toBeNull()
  })

  it('shows the user name and email with dir=auto', () => {
    setup()
    openMenu()
    expect(
      screen.getByText('Alice Smith', { selector: '.user-menu-name' }),
    ).toHaveAttribute('dir', 'auto')
    expect(screen.getByText('alice@example.com')).toHaveAttribute('dir', 'auto')
  })
})
