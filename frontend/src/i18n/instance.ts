// frontend/src/i18n/instance.ts
import { LanguageManager, type StorageLike } from './LanguageManager'

const browserStorage = (): StorageLike | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

const browserLanguages = (): string[] => {
  if (typeof navigator === 'undefined') return []
  return navigator.languages?.length
    ? [...navigator.languages]
    : [navigator.language]
}

/**
 * The one manager the app uses; tests build their own with injected deps.
 * It has no root on purpose: it never touches <html>. Translated screens apply
 * lang/dir themselves with useDocumentLanguage().
 */
export const languageManager = new LanguageManager({
  storage: typeof window === 'undefined' ? null : browserStorage(),
  navigatorLanguages: browserLanguages(),
})
