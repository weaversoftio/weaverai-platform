// frontend/src/i18n/LanguageManager.test.ts
import { describe, it, expect, vi } from 'vitest'
import { LanguageManager, type StorageLike } from './LanguageManager'
import { STORAGE_KEY } from './config'

const memoryStorage = (initial: string | null = null) => {
  let value = initial
  const storage: StorageLike & { value: string | null } = {
    getItem: () => value,
    setItem: (_k, v) => {
      value = v
    },
    get value() {
      return value
    },
  }
  return storage
}

const make = (
  opts: {
    saved?: string | null
    languages?: string[]
    storage?: StorageLike | null
  } = {},
) => {
  const root = document.createElement('html')
  const storage =
    opts.storage === undefined
      ? memoryStorage(opts.saved ?? null)
      : opts.storage
  const manager = new LanguageManager({
    storage,
    navigatorLanguages: opts.languages ?? ['en-US'],
    root,
  })
  return { manager, root, storage }
}

describe('LanguageManager.detect', () => {
  it('defaults to English', () => {
    expect(make().manager.language).toBe('en')
  })
  it('follows the first supported browser language', () => {
    expect(make({ languages: ['fr-FR', 'he-IL', 'en'] }).manager.language).toBe(
      'he',
    )
  })
  it('reads the legacy "iw" tag as Hebrew', () => {
    expect(make({ languages: ['iw'] }).manager.language).toBe('he')
  })
  it('falls back to English for unsupported languages', () => {
    expect(make({ languages: ['fr', 'de'] }).manager.language).toBe('en')
  })
  it('prefers the saved choice over the browser', () => {
    expect(make({ saved: 'en', languages: ['he'] }).manager.language).toBe('en')
    expect(make({ saved: 'he', languages: ['en'] }).manager.language).toBe('he')
  })
  it('ignores an invalid saved value', () => {
    expect(make({ saved: 'fr', languages: ['he'] }).manager.language).toBe('he')
  })
  it('survives storage that throws or is missing', () => {
    const broken: StorageLike = {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    }
    const { manager } = make({ storage: broken, languages: ['he'] })
    expect(manager.language).toBe('he')
    expect(() => manager.set('en')).not.toThrow()
    expect(make({ storage: null }).manager.language).toBe('en')
  })
})

describe('LanguageManager.set', () => {
  it('persists, updates <html lang dir> and notifies once', () => {
    const { manager, root, storage } = make()
    const listener = vi.fn()
    manager.subscribe(listener)
    manager.set('he')
    expect(manager.language).toBe('he')
    expect(manager.dir).toBe('rtl')
    expect(root.lang).toBe('he')
    expect(root.dir).toBe('rtl')
    expect((storage as ReturnType<typeof memoryStorage>).value).toBe('he')
    expect(listener).toHaveBeenCalledTimes(1)
    expect(listener).toHaveBeenCalledWith('he')
  })
  it('does not notify when the language is unchanged', () => {
    const { manager } = make()
    const listener = vi.fn()
    manager.subscribe(listener)
    manager.set('en')
    expect(listener).not.toHaveBeenCalled()
  })
  it('can apply without saving', () => {
    const { manager, storage } = make()
    manager.set('he', { persist: false })
    expect(manager.language).toBe('he')
    expect((storage as ReturnType<typeof memoryStorage>).value).toBeNull()
  })
  it('ignores unsupported codes', () => {
    const { manager } = make()
    manager.set('fr' as never)
    expect(manager.language).toBe('en')
  })
  it('stops notifying after unsubscribe', () => {
    const { manager } = make()
    const listener = vi.fn()
    const off = manager.subscribe(listener)
    off()
    manager.set('he')
    expect(listener).not.toHaveBeenCalled()
  })
  it('uses the documented storage key', () => {
    expect(STORAGE_KEY).toBe('waip_lang')
  })
})
