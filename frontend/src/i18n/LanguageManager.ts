// frontend/src/i18n/LanguageManager.ts
import {
  DEFAULT_LANGUAGE,
  STORAGE_KEY,
  isLanguageCode,
  languageInfo,
  type Direction,
  type LanguageCode,
} from './config'

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

export interface LanguageManagerDeps {
  storage?: StorageLike | null
  navigatorLanguages?: readonly string[]
  root?: HTMLElement | null
}

type Listener = (language: LanguageCode) => void

/**
 * Owns the active UI language: detects it and remembers the visitor's choice.
 * If given a `root`, `set()` also applies lang/dir to it; the constructor never
 * does (the detected language is not applied until something sets it). The app's
 * shared instance has no root, so screens apply lang/dir via useDocumentLanguage.
 * No React and no globals, so it is unit-tested with injected deps.
 */
export class LanguageManager {
  private current: LanguageCode
  private readonly listeners = new Set<Listener>()
  private readonly storage: StorageLike | null
  private readonly root: HTMLElement | null
  private readonly navigatorLanguages: readonly string[]

  constructor(deps: LanguageManagerDeps = {}) {
    this.storage = deps.storage ?? null
    this.root = deps.root ?? null
    this.navigatorLanguages = deps.navigatorLanguages ?? []
    this.current = this.detect()
  }

  get language(): LanguageCode {
    return this.current
  }

  get dir(): Direction {
    return languageInfo(this.current).dir
  }

  /** Saved choice, else the first supported browser language, else English. */
  detect(): LanguageCode {
    const saved = this.read()
    if (saved) return saved
    for (const tag of this.navigatorLanguages) {
      const base = tag.toLowerCase().split('-')[0]
      const code = base === 'iw' ? 'he' : base // "iw" is the legacy Hebrew tag
      if (isLanguageCode(code)) return code
    }
    return DEFAULT_LANGUAGE
  }

  set(language: LanguageCode, options: { persist?: boolean } = {}): void {
    if (!isLanguageCode(language)) return
    if (options.persist ?? true) this.write(language)
    const changed = language !== this.current
    this.current = language
    this.applyToDocument()
    if (changed) this.listeners.forEach((listener) => listener(language))
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  applyToDocument(): void {
    if (!this.root) return
    this.root.lang = this.current
    this.root.dir = this.dir
  }

  private read(): LanguageCode | null {
    try {
      const value = this.storage?.getItem(STORAGE_KEY)
      return isLanguageCode(value) ? value : null
    } catch {
      return null
    }
  }

  private write(language: LanguageCode): void {
    try {
      this.storage?.setItem(STORAGE_KEY, language)
    } catch {
      // Private mode or blocked storage: the choice just is not remembered.
    }
  }
}
