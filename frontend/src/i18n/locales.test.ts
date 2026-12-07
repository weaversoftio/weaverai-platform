// frontend/src/i18n/locales.test.ts
import { describe, it, expect } from 'vitest'
import en from './locales/en.json'
import he from './locales/he.json'

type Tree = { [key: string]: string | Tree }

const flatten = (tree: Tree, prefix = ''): Record<string, string> =>
  Object.entries(tree).reduce<Record<string, string>>((acc, [key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof value === 'string'
      ? { ...acc, [path]: value }
      : { ...acc, ...flatten(value, path) }
  }, {})

// i18next plural suffixes differ per language (Hebrew also has _two).
const baseKey = (key: string) =>
  key.replace(/_(zero|one|two|few|many|other)$/, '')
const keySet = (flat: Record<string, string>) =>
  new Set(Object.keys(flat).map(baseKey))
const placeholders = (text: string) =>
  [...text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((m) => m[1]).sort()

const enFlat = flatten(en as Tree)
const heFlat = flatten(he as Tree)

describe('locale files', () => {
  it('Hebrew has exactly the English keys', () => {
    const missing = [...keySet(enFlat)].filter((k) => !keySet(heFlat).has(k))
    const extra = [...keySet(heFlat)].filter((k) => !keySet(enFlat).has(k))
    expect({ missing, extra }).toEqual({ missing: [], extra: [] })
  })

  it('has no empty values', () => {
    for (const flat of [enFlat, heFlat])
      for (const [key, value] of Object.entries(flat))
        expect(value.trim(), key).not.toBe('')
  })

  it('keeps the same {{placeholders}} in every translation', () => {
    for (const [key, value] of Object.entries(enFlat))
      if (key in heFlat)
        expect(placeholders(heFlat[key]), key).toEqual(placeholders(value))
  })
})
