// frontend/src/i18n/config.ts
export type LanguageCode = 'en' | 'he'
export type Direction = 'ltr' | 'rtl'

export interface LanguageInfo {
  code: LanguageCode
  /** Name in its own language, for accessible labels. */
  nativeLabel: string
  /** Text on the switcher button. */
  shortLabel: string
  dir: Direction
}

export const LANGUAGES: readonly LanguageInfo[] = [
  { code: 'en', nativeLabel: 'English', shortLabel: 'EN', dir: 'ltr' },
  { code: 'he', nativeLabel: 'עברית', shortLabel: 'עב', dir: 'rtl' },
]

export const DEFAULT_LANGUAGE: LanguageCode = 'en'
export const STORAGE_KEY = 'waip_lang'

export const isLanguageCode = (value: unknown): value is LanguageCode =>
  LANGUAGES.some((l) => l.code === value)

export const languageInfo = (code: LanguageCode): LanguageInfo =>
  LANGUAGES.find((l) => l.code === code) ?? LANGUAGES[0]
