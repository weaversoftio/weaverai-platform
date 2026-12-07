import { render, screen, act } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { useLocaleScope, LTR_ISLAND } from './useLocaleScope'
import { switchLanguage } from './i18n'

function Probe() {
  const { lang, dir } = useLocaleScope()
  return <p data-testid="p" lang={lang} dir={dir} />
}

describe('useLocaleScope', () => {
  it('follows the chosen language and never touches <html>', async () => {
    render(<Probe />)
    expect(screen.getByTestId('p')).toHaveAttribute('dir', 'ltr')
    await act(async () => {
      await switchLanguage('he')
    })
    expect(screen.getByTestId('p')).toHaveAttribute('lang', 'he')
    expect(screen.getByTestId('p')).toHaveAttribute('dir', 'rtl')
    expect(document.documentElement.dir).not.toBe('rtl')
    expect(document.documentElement.lang).not.toBe('he')
  })
  it('exposes an English left-to-right island', () => {
    expect(LTR_ISLAND).toEqual({ lang: 'en', dir: 'ltr' })
  })
})
