import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect } from 'vitest'
import LanguageSwitcher from './LanguageSwitcher'
import Ltr from './Ltr'

describe('LanguageSwitcher', () => {
  it('marks the active language and switches the text', async () => {
    const user = userEvent.setup()
    render(<LanguageSwitcher />)
    const group = screen.getByRole('group', { name: 'Language' })
    expect(group).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'EN' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await user.click(screen.getByRole('button', { name: 'עב' }))
    expect(
      await screen.findByRole('group', { name: 'שפה' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'עב' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByRole('button', { name: 'EN' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })

  it('tags each button with its own language for screen readers', () => {
    render(<LanguageSwitcher />)
    expect(screen.getByRole('button', { name: 'עב' })).toHaveAttribute(
      'lang',
      'he',
    )
    expect(screen.getByRole('button', { name: 'EN' })).toHaveAttribute(
      'lang',
      'en',
    )
  })
})

describe('Ltr', () => {
  it('keeps its content left-to-right inside RTL text', () => {
    render(<Ltr>+972 50 123 4567</Ltr>)
    const el = screen.getByText('+972 50 123 4567')
    expect(el.tagName).toBe('BDI')
    expect(el).toHaveAttribute('dir', 'ltr')
  })
})
