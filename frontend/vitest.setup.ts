// frontend/vitest.setup.ts
import '@testing-library/jest-dom/vitest'
import { afterEach } from 'vitest'
import { initI18n, switchLanguage } from '@/i18n'

// Tests assert English text: start every file in English and undo any switch.
await initI18n()
afterEach(async () => {
  await switchLanguage('en')
  localStorage.clear()
})
