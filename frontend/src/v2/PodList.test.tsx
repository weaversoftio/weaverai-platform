import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import PodList from './PodList'
import { podLevel, sortPods } from './podHealth'

const pod = (name: string, status: string, ready = '1/1', extra = {}) => ({
  name,
  status,
  ready,
  restarts: 0,
  age: '3d',
  ...extra,
})

describe('podLevel', () => {
  it('classifies pods', () => {
    expect(podLevel(pod('a', 'Running'))).toBe('green')
    expect(podLevel(pod('a', 'Running', '1/2'))).toBe('yellow')
    expect(podLevel(pod('a', 'Pending', '0/1'))).toBe('yellow')
    expect(podLevel(pod('a', 'CrashLoopBackOff', '0/1'))).toBe('red')
    expect(podLevel(pod('a', 'Succeeded', '0/1'))).toBe('done')
  })

  it('sorts problems first, then by name', () => {
    const names = sortPods([
      pod('z-ok', 'Running'),
      pod('b-wait', 'Pending', '0/1'),
      pod('a-ok', 'Running'),
      pod('c-bad', 'Error', '0/1'),
    ]).map((p) => p.name)
    expect(names).toEqual(['c-bad', 'b-wait', 'a-ok', 'z-ok'])
  })
})

describe('PodList', () => {
  it('shows name, status, ready, restarts and age with a summary', () => {
    render(
      <PodList
        pods={[
          pod('app-1', 'Running', '1/1', { restarts: 2, age: '5h' }),
          pod('app-2', 'Pending', '0/1'),
          pod('job-1', 'Succeeded', '0/1'),
        ]}
      />,
    )
    expect(screen.getByText('1/2 ready')).toBeInTheDocument() // job ignored
    expect(screen.getByText('app-1')).toBeInTheDocument()
    expect(screen.getByText('5h')).toBeInTheDocument()
    expect(screen.getByText('Pending')).toBeInTheDocument()
    expect(screen.getByText('2').className).toContain('v2-pod-warn')
  })

  it('collapses long lists and expands on demand', () => {
    const many = Array.from({ length: 9 }, (_, i) => pod(`p-${i}`, 'Running'))
    render(<PodList pods={many} />)
    expect(screen.queryByText('p-8')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show all 9' }))
    expect(screen.getByText('p-8')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }))
    expect(screen.queryByText('p-8')).toBeNull()
  })

  it('adds a Logs button per pod when onLogs is given', () => {
    const onLogs = vi.fn()
    render(<PodList pods={[pod('app-1', 'Running')]} onLogs={onLogs} />)
    fireEvent.click(screen.getByRole('button', { name: /logs for app-1/i }))
    expect(onLogs).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'app-1' }),
    )
  })

  it('has no Logs button without onLogs', () => {
    render(<PodList pods={[pod('app-1', 'Running')]} />)
    expect(screen.queryByRole('button', { name: /logs/i })).toBeNull()
  })
})

describe('PodList: why a pod is stuck', () => {
  it('shows the reason next to a stuck pod status', () => {
    render(
      <PodList
        pods={[pod('p-1', 'Pending', '0/1', { reason: 'ImagePullBackOff' })]}
      />,
    )
    expect(screen.getByText('Pending')).toBeInTheDocument()
    const reason = screen.getByText('ImagePullBackOff')
    expect(reason.className).toContain('v2-pod-reason')
    expect(reason.getAttribute('title')).toMatch(/pull the image/i)
  })

  it('does not repeat the status as a reason', () => {
    render(
      <PodList pods={[pod('p-1', 'Pending', '0/1', { reason: 'Pending' })]} />,
    )
    expect(screen.getAllByText('Pending')).toHaveLength(1)
  })

  it('offers "Why?" only for pods that are not ready', () => {
    const onWhy = vi.fn()
    const stuck = pod('p-stuck', 'Pending', '0/1')
    render(
      <PodList
        pods={[pod('p-ok', 'Running'), stuck]}
        onLogs={vi.fn()}
        onWhy={onWhy}
      />,
    )
    expect(
      screen.queryByRole('button', { name: /why is p-ok not ready/i }),
    ).toBeNull()
    fireEvent.click(
      screen.getByRole('button', { name: /why is p-stuck not ready/i }),
    )
    expect(onWhy).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'p-stuck' }),
    )
  })

  it('has no Why? buttons when no handler is given', () => {
    render(<PodList pods={[pod('p-stuck', 'Pending', '0/1')]} />)
    expect(screen.queryByRole('button', { name: /why is/i })).toBeNull()
  })

  it('offers "Ask Assistant" only for pods that are not ready, and disables it while asking', () => {
    const onAsk = vi.fn()
    const { rerender } = render(
      <PodList
        pods={[pod('p-ok', 'Running'), pod('p-stuck', 'Pending', '0/1')]}
        onAsk={onAsk}
      />,
    )
    expect(
      screen.queryByRole('button', { name: /ask the assistant about p-ok/i }),
    ).toBeNull()
    fireEvent.click(
      screen.getByRole('button', { name: /ask the assistant about p-stuck/i }),
    )
    expect(onAsk).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'p-stuck' }),
    )
    rerender(
      <PodList
        pods={[pod('p-stuck', 'Pending', '0/1')]}
        onAsk={onAsk}
        askingPod="p-stuck"
      />,
    )
    expect(
      screen.getByRole('button', { name: /ask the assistant about p-stuck/i }),
    ).toBeDisabled()
  })

  it('has no Ask button when no handler is given', () => {
    render(<PodList pods={[pod('p-stuck', 'Pending', '0/1')]} />)
    expect(
      screen.queryByRole('button', { name: /ask the assistant/i }),
    ).toBeNull()
  })
})

describe('PodList: action buttons', () => {
  it('are icon buttons with tooltips, in fixed slots so Logs always lines up', () => {
    const { container } = render(
      <PodList
        pods={[pod('p-ok', 'Running'), pod('p-stuck', 'Pending', '0/1')]}
        onLogs={vi.fn()}
        onWhy={vi.fn()}
        onAsk={vi.fn()}
      />,
    )
    const rows = container.querySelectorAll('.v2-pod-actions')
    expect(rows).toHaveLength(2)
    rows.forEach((row) => {
      expect(row.querySelectorAll('.v2-pod-action-slot')).toHaveLength(3)
    })
    const logsSlot = (row: Element) =>
      Array.from(row.children).findIndex((slot) =>
        slot.querySelector('.v2-pod-logs-btn'),
      )
    expect(logsSlot(rows[0])).toBe(2)
    expect(logsSlot(rows[1])).toBe(2)
    expect(
      screen.getByRole('button', { name: /why is p-stuck not ready/i }),
    ).toHaveAttribute('title', 'Why is it stuck?')
    expect(
      screen.getByRole('button', { name: /ask the assistant about p-stuck/i }),
    ).toHaveAttribute('title', 'Ask the assistant')
    expect(
      screen.getByRole('button', { name: /logs for p-stuck/i }),
    ).toHaveAttribute('title', 'Logs')
  })

  it('show no text labels, only icons', () => {
    render(
      <PodList
        pods={[pod('p-stuck', 'Pending', '0/1')]}
        onLogs={vi.fn()}
        onWhy={vi.fn()}
        onAsk={vi.fn()}
      />,
    )
    for (const b of screen.getAllByRole('button')) {
      expect(b.textContent).toBe('')
      expect(b.querySelector('svg')).not.toBeNull()
    }
  })
})
