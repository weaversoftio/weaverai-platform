import { useSyncExternalStore } from 'react'
import { DEFAULT_LANGUAGE, LANGUAGES, languageInfo } from './config'
import { switchLanguage } from './i18n'
import { languageManager } from './instance'

const subscribe = (onChange: () => void) =>
  languageManager.subscribe(() => onChange())

/** The active language, its direction, the choices, and a setter that loads then switches. */
export function useLanguage() {
  const language = useSyncExternalStore(
    subscribe,
    () => languageManager.language,
    () => DEFAULT_LANGUAGE,
  )
  return {
    language,
    dir: languageInfo(language).dir,
    languages: LANGUAGES,
    setLanguage: switchLanguage,
  }
}
