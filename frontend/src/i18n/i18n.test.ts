// frontend/src/i18n/i18n.test.ts
import { describe, it, expect, afterEach } from 'vitest'
import { i18n, initI18n, switchLanguage, loaders } from './i18n'
import { languageManager } from './instance'

afterEach(async () => {
  await switchLanguage('en')
  localStorage.clear()
})

describe('i18n core', () => {
  // Runs first on purpose: a failed load leaves no bundle behind, so the later
  // tests can still load Hebrew for real.
  it('falls back to English and ltr when the Hebrew chunk fails to load', async () => {
    const original = loaders.he
    loaders.he = () => Promise.reject(new Error('chunk failed'))
    try {
      await switchLanguage('he')
      expect(languageManager.language).toBe('en')
      expect(languageManager.dir).toBe('ltr')
      expect(i18n.t('common.language')).toBe('Language')
    } finally {
      loaders.he = original
    }
  })

  it('initialises once with English bundled', async () => {
    await initI18n()
    await initI18n()
    expect(i18n.isInitialized).toBe(true)
    expect(i18n.t('common.language')).toBe('Language')
  })

  it('switches to Hebrew: text, manager direction and the saved choice', async () => {
    await switchLanguage('he')
    expect(i18n.t('common.language')).toBe('שפה')
    expect(languageManager.dir).toBe('rtl')
    expect(localStorage.getItem('waip_lang')).toBe('he')
    await switchLanguage('en')
    expect(i18n.t('common.language')).toBe('Language')
    expect(languageManager.dir).toBe('ltr')
  })
})
