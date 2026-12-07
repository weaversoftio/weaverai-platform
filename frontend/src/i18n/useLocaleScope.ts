import type { Direction, LanguageCode } from './config'
import { useLanguage } from './useLanguage'

/**
 * lang + dir for a translated area of the app. Put them on that area's root
 * element. In the app the page <html> stays en/ltr; only the login
 * pages (useDocumentLanguage) change it.
 */
export function useLocaleScope(): { lang: LanguageCode; dir: Direction } {
  const { language, dir } = useLanguage()
  return { lang: language, dir }
}

/** Untranslated content inside a translated area keeps English and left-to-right. */
export const LTR_ISLAND = { lang: 'en', dir: 'ltr' } as const
