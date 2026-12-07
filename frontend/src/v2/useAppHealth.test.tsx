import { describe, it, expect, vi, beforeEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { useAppHealth } from './useAppHealth'
import { appSeries, resetHealthHistory } from './healthHistory'

const api = vi.hoisted(() => ({ health: vi.fn() }))
vi.mock('@/services/api', () => ({ getComponentsHealth: api.health }))
// Run the poll task once, immediately, with no timers.
vi.mock('@/utils/adaptivePoll', () => ({
  startAdaptivePoll: (task: () => Promise<boolean>) => {
    void task().catch(() => {})
    return () => {}
  },
}))

describe('useAppHealth', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    localStorage.clear()
    resetHealthHistory()
  })

  it('returns the health and records it in the history', async () => {
    api.health.mockResolvedValue({
      a: { ready: 1, total: 2, failing: 0, level: 'yellow', namespace: 'apps' },
    })
    const { result } = renderHook(() => useAppHealth(['a']))
    await waitFor(() => expect(result.current.health).not.toBeNull())
    expect(result.current.health?.a.level).toBe('yellow')
    expect(appSeries('a')).toHaveLength(1)
    expect(appSeries('a')[0]).toMatchObject({ r: 0.5, level: 'yellow' })
  })
})
