// frontend/src/i18n/i18n.ts
import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from './locales/en.json'
import { DEFAULT_LANGUAGE, type LanguageCode } from './config'
import { languageManager } from './instance'

type Bundle = typeof en

/** Non-English languages are separate chunks, loaded on demand. Mutable for tests. */
export const loaders: Record<
  Exclude<LanguageCode, 'en'>,
  () => Promise<{ default: Bundle }>
> = {
  he: () => import('./locales/he.json'),
}

export const i18n = i18next.createInstance()

/** How long a language chunk may take before we give up and stay in English. Mutable for tests. */
export const loadTiming = { timeoutMs: 4000 }

async function loadBundle(code: LanguageCode): Promise<void> {
  if (code === 'en' || i18n.hasResourceBundle(code, 'translation')) return
  let timer: ReturnType<typeof setTimeout> | undefined
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(
      () => reject(new Error('language bundle timed out')),
      loadTiming.timeoutMs,
    )
  })
  try {
    const bundle = await Promise.race([loaders[code](), timeout])
    i18n.addResourceBundle(code, 'translation', bundle.default, true, true)
  } finally {
    clearTimeout(timer)
  }
}

/**
 * Loads and activates `code`; on any failure (or timeout) stays in English.
 * `isStale` lets a newer request cancel this one before it changes the text.
 * Returns what is active.
 */
async function activate(
  code: LanguageCode,
  isStale: () => boolean = () => false,
): Promise<LanguageCode> {
  try {
    await loadBundle(code)
    if (isStale()) return code
    await i18n.changeLanguage(code)
    return code
  } catch {
    if (isStale()) return DEFAULT_LANGUAGE
    await i18n.changeLanguage(DEFAULT_LANGUAGE)
    return DEFAULT_LANGUAGE
  }
}

let initPromise: Promise<void> | null = null

async function runInit(): Promise<void> {
  await i18n.use(initReactI18next).init({
    lng: DEFAULT_LANGUAGE,
    fallbackLng: DEFAULT_LANGUAGE,
    defaultNS: 'translation',
    resources: { en: { translation: en } },
    interpolation: { escapeValue: false }, // React already escapes
  })
  const active = await activate(languageManager.language)
  // The detected language is not a user choice yet, so it is not saved.
  // <html lang dir> is not touched here: translated screens apply it themselves.
  languageManager.set(active, { persist: false })
}

/**
 * Call once before the first render, so a Hebrew visitor never sees an English
 * flash. Concurrent calls share one init. It can reject (e.g. i18next init
 * fails), so callers must render regardless.
 */
export function initI18n(): Promise<void> {
  if (!initPromise) initPromise = runInit()
  return initPromise
}

let latestSwitch = 0

/** The visitor's explicit choice: load, switch text, then save. Only the latest request wins. */
export async function switchLanguage(code: LanguageCode): Promise<void> {
  const request = ++latestSwitch
  const active = await activate(code, () => request !== latestSwitch)
  if (request !== latestSwitch) return
  languageManager.set(active, { persist: active === code })
}
