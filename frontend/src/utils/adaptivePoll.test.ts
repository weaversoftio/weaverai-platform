import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { notifyOperationsChanged, startAdaptivePoll } from './adaptivePoll'

const flush = async (ms = 0) => {
  await vi.advanceTimersByTimeAsync(ms)
}
const opts = { activeMs: 1000, idleMs: 10000, maxBackoffMs: 8000, boostMs: 5000 }

describe('startAdaptivePoll', () => {
  let stop: (() => void) | undefined
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => {
    stop?.()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('runs now, then slowly while idle', async () => {
    const task = vi.fn().mockResolvedValue(false)
    stop = startAdaptivePoll(task, opts)
    await flush(0)
    expect(task).toHaveBeenCalledTimes(1)
    await flush(9000)
    expect(task).toHaveBeenCalledTimes(1)
    await flush(1000)
    expect(task).toHaveBeenCalledTimes(2)
  })

  it('polls fast while the task reports activity', async () => {
    const task = vi.fn().mockResolvedValue(true)
    stop = startAdaptivePoll(task, opts)
    await flush(3500)
    expect(task.mock.calls.length).toBe(4) // t=0,1,2,3 s
  })

  it('backs off exponentially on errors, capped, and recovers', async () => {
    const task = vi.fn().mockRejectedValue(new Error('x'))
    stop = startAdaptivePoll(task, opts)
    await flush(0) // fail #1 -> next in 2 s
    await flush(2000) // fail #2 -> next in 4 s
    await flush(4000) // fail #3 -> next in 8 s (cap)
    expect(task).toHaveBeenCalledTimes(3)
    await flush(7999)
    expect(task).toHaveBeenCalledTimes(3)
    task.mockResolvedValue(false)
    await flush(1)
    expect(task).toHaveBeenCalledTimes(4)
    await flush(9999)
    expect(task).toHaveBeenCalledTimes(4) // idle interval again
  })

  it('does not poll while hidden and resumes immediately when visible', async () => {
    const vis = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const task = vi.fn().mockResolvedValue(false)
    stop = startAdaptivePoll(task, opts)
    await flush(60000)
    expect(task).not.toHaveBeenCalled()
    vis.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    await flush(0)
    expect(task).toHaveBeenCalledTimes(1)
  })

  it('a changed signal refreshes now and polls fast for the boost window', async () => {
    const task = vi.fn().mockResolvedValue(false)
    stop = startAdaptivePoll(task, opts)
    await flush(0)
    notifyOperationsChanged()
    await flush(0)
    expect(task).toHaveBeenCalledTimes(2)
    await flush(3000)
    expect(task.mock.calls.length).toBe(5) // fast inside the window
    await flush(3000) // window (5 s) over -> back to idle
    const n = task.mock.calls.length
    await flush(5000)
    expect(task.mock.calls.length).toBe(n)
  })

  it('never overlaps runs and stops cleanly', async () => {
    let resolve!: (v: boolean) => void
    const task = vi.fn().mockImplementation(() => new Promise<boolean>((r) => (resolve = r)))
    stop = startAdaptivePoll(task, opts)
    notifyOperationsChanged()
    notifyOperationsChanged()
    await flush(0)
    expect(task).toHaveBeenCalledTimes(1)
    resolve(false)
    await flush(0)
    stop()
    await flush(60000)
    expect(task).toHaveBeenCalledTimes(1)
  })
})
