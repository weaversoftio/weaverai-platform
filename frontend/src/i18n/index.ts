// frontend/src/i18n/index.ts
export { i18n, initI18n, switchLanguage } from './i18n'
export { languageManager } from './instance'
export {
  LANGUAGES,
  DEFAULT_LANGUAGE,
  type LanguageCode,
  type Direction,
} from './config'
export { useLanguage } from './useLanguage'
export { useDocumentLanguage } from './useDocumentLanguage'
export { default as LanguageSwitcher } from './LanguageSwitcher'
export { default as Ltr } from './Ltr'
export { useLocaleScope, LTR_ISLAND } from './useLocaleScope'
export {
  TRANSLATED_ROUTE_PREFIXES,
  isTranslatedRoute,
} from './translatedRoutes'
