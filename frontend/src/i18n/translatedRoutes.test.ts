import { describe, it, expect } from 'vitest'
import {
  isTranslatedRoute,
  TRANSLATED_ROUTE_PREFIXES,
} from './translatedRoutes'

describe('isTranslatedRoute', () => {
  it('is empty in Stage 2: no page is translated yet', () => {
    expect(TRANSLATED_ROUTE_PREFIXES).toEqual([])
    expect(isTranslatedRoute('/cluster/overview')).toBe(false)
  })
  it('matches a prefix and its sub-paths, ignores a trailing slash', () => {
    const prefixes = ['/cluster', '/skills/installed']
    expect(isTranslatedRoute('/cluster', prefixes)).toBe(true)
    expect(isTranslatedRoute('/cluster/', prefixes)).toBe(true)
    expect(isTranslatedRoute('/cluster/overview', prefixes)).toBe(true)
    expect(isTranslatedRoute('/skills/installed', prefixes)).toBe(true)
  })
  it('does not match look-alike prefixes', () => {
    const prefixes = ['/cluster']
    expect(isTranslatedRoute('/clusterfoo', prefixes)).toBe(false)
    expect(isTranslatedRoute('/skills/installed', prefixes)).toBe(false)
    expect(isTranslatedRoute('', prefixes)).toBe(false)
  })
})
