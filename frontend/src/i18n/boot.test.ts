// frontend/src/i18n/boot.test.ts
// The Hebrew startup path: each test loads a fresh copy of the i18n modules
// after setting up storage / browser languages, like a page load would.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

async function boot() {
  vi.resetModules()
  return import('./i18n')
}

beforeEach(() => {
  localStorage.clear()
})
afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('boot with a stored Hebrew choice', () => {
  it('starts in Hebrew', async () => {
    localStorage.setItem('waip_lang', 'he')
    const m = await boot()
    await m.initI18n()
    expect(m.i18n.t('common.language')).toBe('שפה')
    expect(localStorage.getItem('waip_lang')).toBe('he')
  })

  it('does not save a language that was only detected from the browser', async () => {
    vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['he-IL'])
    const m = await boot()
    await m.initI18n()
    expect(m.i18n.t('common.language')).toBe('שפה')
    expect(localStorage.getItem('waip_lang')).toBeNull()
  })

  it('starts in English and keeps the stored choice when the chunk fails', async () => {
    localStorage.setItem('waip_lang', 'he')
    const m = await boot()
    m.loaders.he = () => Promise.reject(new Error('chunk failed'))
    await m.initI18n()
    expect(m.i18n.t('common.language')).toBe('Language')
    expect(localStorage.getItem('waip_lang')).toBe('he')
    expect(document.documentElement.dir).not.toBe('rtl')
  })

  it('starts in English and keeps the stored choice when the chunk never arrives', async () => {
    localStorage.setItem('waip_lang', 'he')
    const m = await boot()
    m.loadTiming.timeoutMs = 20
    m.loaders.he = () => new Promise(() => {})
    await m.initI18n()
    expect(m.i18n.t('common.language')).toBe('Language')
    expect(localStorage.getItem('waip_lang')).toBe('he')
  })
})

describe('init and switching', () => {
  it('runs init once for concurrent calls', async () => {
    const m = await boot()
    const spy = vi.spyOn(m.i18n, 'init')
    await Promise.all([m.initI18n(), m.initI18n()])
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('a fast he then en switch ends in English and saves English', async () => {
    const m = await boot()
    await m.initI18n()
    const real = m.loaders.he
    m.loaders.he = () =>
      new Promise((resolve) => setTimeout(() => resolve(real()), 30))
    const first = m.switchLanguage('he')
    const second = m.switchLanguage('en')
    await Promise.all([first, second])
    expect(m.i18n.t('common.language')).toBe('Language')
    expect(localStorage.getItem('waip_lang')).toBe('en')
  })

  it('rejects unknown translation keys at compile time', async () => {
    const m = await boot()
    await m.initI18n()
    // @ts-expect-error "titel" is not a key in en.json
    m.i18n.t('auth.login.titel')
  })
})
