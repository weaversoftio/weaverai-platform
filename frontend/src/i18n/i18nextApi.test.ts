// frontend/src/i18n/i18nextApi.test.ts
import i18next from 'i18next'
import { describe, it, expect } from 'vitest'

// Guards the exact i18next calls src/i18n relies on, so an upgrade that changes
// them fails here instead of in the UI.
describe('i18next API contract', () => {
  it('supports instances, interpolation, plurals and lazy bundles', async () => {
    const i = i18next.createInstance()
    await i.init({
      lng: 'en',
      fallbackLng: 'en',
      resources: {
        en: {
          translation: {
            hi: 'Hi {{name}}',
            n_one: '{{count}} item',
            n_other: '{{count}} items',
          },
        },
      },
      interpolation: { escapeValue: false },
    })
    // The app's typed keys (i18next.d.ts) don't cover this throwaway instance.
    const tr = i.t as unknown as (key: string, opts?: object) => string
    expect(i.isInitialized).toBe(true)
    expect(tr('hi', { name: 'Ada' })).toBe('Hi Ada')
    expect(tr('n', { count: 1 })).toBe('1 item')
    expect(tr('n', { count: 2 })).toBe('2 items')

    expect(i.hasResourceBundle('he', 'translation')).toBe(false)
    i.addResourceBundle(
      'he',
      'translation',
      {
        hi: 'שלום {{name}}',
        n_one: 'פריט אחד',
        n_two: 'שני פריטים',
        n_other: '{{count}} פריטים',
      },
      true,
      true,
    )
    expect(i.hasResourceBundle('he', 'translation')).toBe(true)
    await i.changeLanguage('he')
    expect(i.language).toBe('he')
    expect(tr('hi', { name: 'Ada' })).toBe('שלום Ada')
    expect(tr('n', { count: 2 })).toBe('שני פריטים')
  })
})
