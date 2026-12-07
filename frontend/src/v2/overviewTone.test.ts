import { describe, it, expect } from 'vitest'
import { appsTone, attentionTone, podsTone, seriesDomain } from './overviewTone'

describe('overview tones follow the state, not the slot', () => {
  it('apps healthy: grey until loaded, then green / amber / red', () => {
    expect(appsTone(false, 0, 0)).toBeUndefined()
    expect(appsTone(true, 0, 0)).toBe('green')
    expect(appsTone(true, 0, 2)).toBe('yellow')
    expect(appsTone(true, 1, 2)).toBe('red')
  })

  it('needs attention is green at zero, so it is never a red "slot"', () => {
    expect(attentionTone(true, 0, 0)).toBe('green')
    expect(attentionTone(true, 0, 1)).toBe('yellow')
    expect(attentionTone(true, 2, 3)).toBe('red')
    expect(attentionTone(false, 0, 0)).toBeUndefined()
  })

  it('pods running is blue unless pods are pending or failed', () => {
    expect(podsTone({ pending: 0, failed: 0 })).toBe('blue')
    expect(podsTone({ pending: 3, failed: 0 })).toBe('yellow')
    expect(podsTone({ pending: 3, failed: 1 })).toBe('red')
  })
})

describe('seriesDomain', () => {
  it('zooms a ratio into 0.1 below its lowest reading (so small changes show), up to 1', () => {
    const [lo, hi] = seriesDomain('ratio', [0.2, 0.9])
    expect(lo).toBeCloseTo(0.1)
    expect(hi).toBe(1)
    expect(seriesDomain('ratio', [1, 1])[0]).toBeCloseTo(0.9)
    expect(seriesDomain('ratio', [0.05, 1])).toEqual([0, 1]) // never below zero
    expect(seriesDomain('ratio', [])).toEqual([0, 1])
  })

  it('uses a 0..max range for counts', () => {
    expect(seriesDomain('count', [0, 1, 3])).toEqual([0, 3])
    expect(seriesDomain('count', [0, 0])).toEqual([0, 1]) // never a flat domain
    expect(seriesDomain('count', [])).toEqual([0, 1])
  })
})
