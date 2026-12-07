import { describe, it, expect, beforeEach, vi } from 'vitest'
import type { AppHealth } from '@/services/api'
import {
  MAX_AGE_MS,
  MAX_SAMPLES,
  MIN_GAP_MS,
  aggregateSeries,
  appSeries,
  recordHealth,
  reloadHealthHistory,
  resetHealthHistory,
} from './healthHistory'

const h = (
  level: AppHealth['level'],
  ready: number,
  total: number,
  failing = 0,
) => ({ ready, total, failing, level, namespace: 'apps' }) as AppHealth

const T0 = 1_000_000

describe('healthHistory', () => {
  beforeEach(() => {
    localStorage.clear()
    resetHealthHistory()
  })

  it('records one sample per app plus an aggregate', () => {
    const ok = recordHealth(
      { a: h('green', 2, 2), b: h('red', 1, 3, 1), c: h('yellow', 0, 1) },
      T0,
    )
    expect(ok).toBe(true)
    expect(appSeries('a')).toEqual([{ t: T0, r: 1, level: 'green' }])
    expect(appSeries('b')[0].r).toBeCloseTo(1 / 3)
    expect(appSeries('b')[0].level).toBe('red')
    expect(appSeries('c')[0].r).toBe(0)
    const [agg] = aggregateSeries()
    expect(agg.healthy).toBeCloseTo(1 / 3) // 1 of 3 apps green
    expect(agg.attention).toBe(2) // red + yellow
    expect(agg.pods).toBeCloseTo(3 / 6) // 3 of 6 pods ready
  })

  it('ignores samples that come sooner than the minimum gap', () => {
    recordHealth({ a: h('green', 1, 1) }, T0)
    expect(recordHealth({ a: h('green', 1, 1) }, T0 + MIN_GAP_MS - 1)).toBe(
      false,
    )
    expect(recordHealth({ a: h('red', 0, 1) }, T0 + MIN_GAP_MS)).toBe(true)
    expect(appSeries('a').map((s) => s.level)).toEqual(['green', 'red'])
  })

  it('keeps only the newest samples', () => {
    for (let i = 0; i < MAX_SAMPLES + 5; i++) {
      recordHealth({ a: h('green', 1, 1) }, T0 + i * MIN_GAP_MS)
    }
    expect(appSeries('a')).toHaveLength(MAX_SAMPLES)
    expect(aggregateSeries()).toHaveLength(MAX_SAMPLES)
    expect(appSeries('a')[0].t).toBe(T0 + 5 * MIN_GAP_MS)
  })

  it('drops samples older than the maximum age', () => {
    recordHealth({ a: h('green', 1, 1) }, T0)
    recordHealth({ a: h('green', 1, 1) }, T0 + MAX_AGE_MS + MIN_GAP_MS)
    expect(appSeries('a')).toHaveLength(1)
    expect(appSeries('a')[0].t).toBe(T0 + MAX_AGE_MS + MIN_GAP_MS)
  })

  it('forgets apps that are no longer present', () => {
    recordHealth({ a: h('green', 1, 1), gone: h('green', 1, 1) }, T0)
    recordHealth({ a: h('green', 1, 1) }, T0 + MIN_GAP_MS)
    expect(appSeries('gone')).toEqual([])
  })

  it('records nothing for an empty health map', () => {
    expect(recordHealth({}, T0)).toBe(false)
    expect(aggregateSeries()).toEqual([])
  })

  it('survives a reload through localStorage', () => {
    recordHealth({ a: h('green', 1, 2) }, T0)
    reloadHealthHistory()
    expect(appSeries('a')).toEqual([{ t: T0, r: 0.5, level: 'green' }])
    expect(aggregateSeries()).toHaveLength(1)
  })

  it('copes with corrupt or unavailable storage', () => {
    localStorage.setItem('waip_health_history_v1', '{not json')
    reloadHealthHistory()
    expect(appSeries('a')).toEqual([])
    const spy = vi
      .spyOn(Storage.prototype, 'setItem')
      .mockImplementation(() => {
        throw new Error('quota')
      })
    expect(recordHealth({ a: h('green', 1, 1) }, T0)).toBe(true)
    expect(appSeries('a')).toHaveLength(1)
    spy.mockRestore()
  })
})
