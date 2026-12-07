import { describe, it, expect, beforeEach } from 'vitest'
import { readSidebarCache, writeSidebarCache } from './sidebarCache'

describe('sidebarCache', () => {
  beforeEach(() => localStorage.clear())

  it('returns the fallback when empty or corrupt', () => {
    expect(readSidebarCache('k', [1])).toEqual([1])
    localStorage.setItem('waip_sidebar_cache:k', '{oops')
    expect(readSidebarCache('k', [1])).toEqual([1])
  })

  it('round-trips values', () => {
    writeSidebarCache('k', [{ name: 'a' }])
    expect(readSidebarCache('k', [])).toEqual([{ name: 'a' }])
  })
})
