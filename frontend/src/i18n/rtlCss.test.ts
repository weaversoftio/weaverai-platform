import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, it, expect } from 'vitest'

// CSS files already converted to logical properties. Each stage appends its files.
// A deliberate physical declaration carries an `rtl-ok` comment on the same line.
const MIGRATED_CSS = [
  '../pages/Auth/LoginPage.css',
  './LanguageSwitcher.css',
  '../components/Layout/Layout.css',
  '../components/Layout/Sidebar.css',
  '../components/Layout/TopBar.css',
  '../components/Layout/UserMenu.css',
  '../components/Layout/OperationsStrip.css',
  '../components/Feedback/FeedbackDialog.css',
  '../components/GlobalSearch/GlobalSearchOverlay.css',
  '../v2/v2.css',
  '../components/Attention/AttentionBell.css',
]

const PHYSICAL = [
  /(?<![-\w])(left|right)\s*:/,
  /(margin|padding)-(left|right)\s*:/,
  /border-(left|right)(-\w+)?\s*:/,
  /border-(top|bottom)-(left|right)-radius\s*:/,
  /text-align\s*:\s*(left|right)\b/,
  /float\s*:\s*(left|right)\b/,
]

/**
 * A `border-radius` shorthand whose corners differ left to right (top-left vs
 * top-right, bottom-left vs bottom-right) does not mirror in RTL.
 */
export function hasAsymmetricRadius(line: string): boolean {
  const m = /(?<![-\w])border-radius\s*:\s*([^;/]+)/.exec(line)
  if (!m) return false
  const v = m[1].trim().split(/\s+/)
  if (v.length < 2 || v.length > 4) return false
  const [tl, tr, br, bl] = [v[0], v[1], v[2] ?? v[0], v[3] ?? v[1]]
  return tl !== tr || bl !== br
}

describe('hasAsymmetricRadius', () => {
  it('flags corners that differ left to right', () => {
    expect(hasAsymmetricRadius('  border-radius: 0 8px 8px 0;')).toBe(true)
    expect(hasAsymmetricRadius('border-radius: 4px 0;')).toBe(true)
  })
  it('accepts symmetric radii', () => {
    expect(hasAsymmetricRadius('border-radius: 8px;')).toBe(false)
    expect(hasAsymmetricRadius('border-radius: 8px 8px 0 0;')).toBe(false)
    expect(hasAsymmetricRadius('border-radius: 0 0 8px 8px;')).toBe(false)
    expect(hasAsymmetricRadius('border-start-start-radius: 0;')).toBe(false)
  })
})

describe('migrated CSS uses logical properties', () => {
  for (const file of MIGRATED_CSS) {
    it(file, () => {
      const css = fs.readFileSync(
        fileURLToPath(new URL(file, import.meta.url)),
        'utf8',
      )
      const offenders = css
        .split('\n')
        .map((line, i) => ({ line, n: i + 1 }))
        .filter(({ line }) => !line.includes('rtl-ok'))
        .filter(
          ({ line }) =>
            PHYSICAL.some((re) => re.test(line)) || hasAsymmetricRadius(line),
        )
        .map(({ line, n }) => `${file}:${n}: ${line.trim()}`)
      expect(offenders).toEqual([])
    })
  }
})
