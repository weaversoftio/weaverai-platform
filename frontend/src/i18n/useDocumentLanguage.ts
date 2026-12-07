import { useEffect } from 'react'
import { DEFAULT_LANGUAGE, languageInfo } from './config'
import { useLanguage } from './useLanguage'

/**
 * Shows the active language on <html lang dir> while the calling screen is
 * mounted, and restores English/ltr when it unmounts. Only translated screens
 * call this; everything else stays en/ltr until its own stage.
 */
export function useDocumentLanguage(): void {
  const { language, dir } = useLanguage()
  useEffect(() => {
    const root = document.documentElement
    root.lang = language
    root.dir = dir
  }, [language, dir])
  useEffect(
    () => () => {
      const root = document.documentElement
      root.lang = DEFAULT_LANGUAGE
      root.dir = languageInfo(DEFAULT_LANGUAGE).dir
    },
    [],
  )
}
