import { describe, it, expect } from 'vitest'
import {
  formatDate,
  formatTime,
  inDateRange,
  pageCount,
  pageSlice,
  parseUtc,
} from './inboxUtils'

describe('inboxUtils', () => {
  it('formats dates as dd/mm/yyyy and times as HH:mm', () => {
    const d = new Date(2026, 0, 5, 9, 7)
    expect(formatDate(d)).toBe('05/01/2026')
    expect(formatTime(d)).toBe('09:07')
  })

  it('reads zone-less timestamps as UTC', () => {
    expect(parseUtc('2026-10-14T10:00:00').toISOString()).toBe(
      '2026-10-14T10:00:00.000Z',
    )
    expect(parseUtc('2026-10-14T10:00:00+02:00').toISOString()).toBe(
      '2026-10-14T08:00:00.000Z',
    )
  })

  it('filters by an inclusive local-day range with open bounds', () => {
    const iso = new Date(2026, 9, 14, 12, 0).toISOString()
    expect(inDateRange(iso, '', '')).toBe(true)
    expect(inDateRange(iso, '2026-10-14', '2026-10-14')).toBe(true)
    expect(inDateRange(iso, '2026-10-15', '')).toBe(false)
    expect(inDateRange(iso, '', '2026-10-13')).toBe(false)
  })

  it('pages in tens', () => {
    const rows = Array.from({ length: 25 }, (_, n) => n)
    expect(pageCount(0)).toBe(1)
    expect(pageCount(25)).toBe(3)
    expect(pageSlice(rows, 3)).toEqual([20, 21, 22, 23, 24])
  })
})
