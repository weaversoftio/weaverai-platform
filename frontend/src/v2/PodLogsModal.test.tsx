import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import PodLogsModal from './PodLogsModal'

const flush = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

describe('PodLogsModal', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('polls on an interval and shows new output', async () => {
    const fetchLogs = vi
      .fn()
      .mockResolvedValueOnce({ logs: 'line 1' })
      .mockResolvedValue({ logs: 'line 1\nline 2' })
    render(
      <PodLogsModal
        podName="p"
        fetchLogs={fetchLogs}
        onClose={() => {}}
        intervalMs={1000}
      />,
    )
    expect(
      screen.getByRole('status', { name: /loading logs/i }),
    ).toBeInTheDocument()
    await flush(0)
    expect(screen.getByText('line 1')).toBeInTheDocument()
    expect(fetchLogs).toHaveBeenCalledWith(300)
    await flush(1000)
    expect(screen.getByText(/line 2/)).toBeInTheDocument()
    expect(fetchLogs.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('stops polling when paused and resumes after', async () => {
    const fetchLogs = vi.fn().mockResolvedValue({ logs: 'x' })
    render(
      <PodLogsModal
        podName="p"
        fetchLogs={fetchLogs}
        onClose={() => {}}
        intervalMs={1000}
      />,
    )
    await flush(0)
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }))
    const callsWhenPaused = fetchLogs.mock.calls.length
    await flush(5000)
    expect(fetchLogs.mock.calls.length).toBe(callsWhenPaused)
    expect(screen.getByText('Paused')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    await flush(0)
    expect(fetchLogs.mock.calls.length).toBeGreaterThan(callsWhenPaused)
  })

  it('keeps the last output on error and backs off', async () => {
    const fetchLogs = vi
      .fn()
      .mockResolvedValueOnce({ logs: 'kept output' })
      .mockRejectedValue(new Error('boom'))
    render(
      <PodLogsModal
        podName="p"
        fetchLogs={fetchLogs}
        onClose={() => {}}
        intervalMs={1000}
      />,
    )
    await flush(0)
    await flush(1000)
    expect(screen.getByRole('alert').textContent).toMatch(
      /last successful read/,
    )
    expect(screen.getByText('kept output')).toBeInTheDocument()
    const afterFirstError = fetchLogs.mock.calls.length
    await flush(1000) // backoff is 2s+, so no new call yet
    expect(fetchLogs.mock.calls.length).toBe(afterFirstError)
  })

  it('does not poll while the tab is hidden', async () => {
    const fetchLogs = vi.fn().mockResolvedValue({ logs: 'x' })
    const vis = vi
      .spyOn(document, 'visibilityState', 'get')
      .mockReturnValue('hidden')
    render(
      <PodLogsModal
        podName="p"
        fetchLogs={fetchLogs}
        onClose={() => {}}
        intervalMs={1000}
      />,
    )
    await flush(3000)
    expect(fetchLogs).not.toHaveBeenCalled()
    vis.mockReturnValue('visible')
    await flush(1000)
    expect(fetchLogs).toHaveBeenCalled()
    vis.mockRestore()
  })

  it('closes on Escape and stops polling after unmount', async () => {
    const onClose = vi.fn()
    const fetchLogs = vi.fn().mockResolvedValue({ logs: 'x' })
    const { unmount } = render(
      <PodLogsModal
        podName="p"
        fetchLogs={fetchLogs}
        onClose={onClose}
        intervalMs={1000}
      />,
    )
    await flush(0)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
    unmount()
    const calls = fetchLogs.mock.calls.length
    await flush(5000)
    expect(fetchLogs.mock.calls.length).toBe(calls)
  })
})
