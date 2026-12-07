import { describe, it, expect, vi, beforeEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { CatalogDataContext } from '@/contexts/CatalogDataContext'
import { useAttention } from './useAttention'

const api = vi.hoisted(() => ({ health: vi.fn(), serving: vi.fn() }))

vi.mock('@/services/api', () => ({
  getComponentsHealth: api.health,
  getInferenceMonitoringAttention: api.serving,
}))
// Run each poll task once, immediately; no timers.
vi.mock('@/utils/adaptivePoll', () => ({
  startAdaptivePoll: (task: () => Promise<boolean>) => {
    void task().catch(() => {})
    return () => {}
  },
}))

const comp = (name: string, extra = {}) => ({
  name,
  app_name: name.toUpperCase(),
  category: 'custom',
  status: 'installed',
  ...extra,
})
const wrapper =
  (apps: ReturnType<typeof comp>[]) =>
  ({ children }: { children: ReactNode }) => (
    <CatalogDataContext.Provider
      value={{
        categories: [],
        componentsWithUI: apps,
        categoriesLoaded: true,
        componentsLoaded: true,
      }}
    >
      {children}
    </CatalogDataContext.Provider>
  )
const h = (level: string, ready = 1, total = 1, failing = 0) => ({
  ready,
  total,
  failing,
  level,
  namespace: 'apps',
})

describe('useAttention', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.serving.mockResolvedValue({ items: [] })
  })

  it('merges failing apps and serving items, failing first', async () => {
    api.health.mockResolvedValue({ bad: h('red', 1, 2, 1), ok: h('green') })
    api.serving.mockResolvedValue({
      items: [
        {
          source: 'import',
          id: 7,
          name: 'qwen',
          summary: 'Import failed',
          status: 'failed',
        },
      ],
    })
    const { result } = renderHook(() => useAttention(), {
      wrapper: wrapper([comp('bad'), comp('ok')]),
    })
    await waitFor(() => expect(result.current.items).toHaveLength(2))
    expect(
      result.current.items.map((i) => [i.source, i.title, i.severity]),
    ).toEqual([
      ['app', 'BAD', 'red'],
      ['serving', 'qwen', 'red'],
    ])
    expect(api.health).toHaveBeenCalledWith(['bad', 'ok'])
  })

  it('still shows app problems when the serving source fails', async () => {
    api.health.mockResolvedValue({ bad: h('red', 0, 1, 1) })
    api.serving.mockRejectedValue(new Error('403'))
    const { result } = renderHook(() => useAttention(), {
      wrapper: wrapper([comp('bad')]),
    })
    await waitFor(() => expect(result.current.items).toHaveLength(1))
    expect(result.current.items[0].title).toBe('BAD')
  })

  it('does not hold back a "Starting" app forever: it is hidden at first', async () => {
    api.health.mockResolvedValue({ slow: h('yellow', 0, 1) })
    const { result } = renderHook(() => useAttention(), {
      wrapper: wrapper([comp('slow')]),
    })
    await waitFor(() => expect(api.health).toHaveBeenCalled())
    expect(result.current.items).toEqual([])
  })

  it('ignores apps that are not installed', async () => {
    api.health.mockResolvedValue({})
    const { result } = renderHook(() => useAttention(), {
      wrapper: wrapper([comp('gone', { status: 'available' })]),
    })
    await waitFor(() => expect(api.serving).toHaveBeenCalled())
    expect(api.health).not.toHaveBeenCalled()
    expect(result.current.items).toEqual([])
  })
})
