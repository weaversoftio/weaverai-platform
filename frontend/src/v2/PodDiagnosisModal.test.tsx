import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import PodDiagnosisModal from './PodDiagnosisModal'
import type { PodDiagnosis } from '@/types/domain'

const diagnosis = (over: Partial<PodDiagnosis> = {}): PodDiagnosis => ({
  pod: 'acmeops-1',
  namespace: 'apps',
  phase: 'Pending',
  headline: "Can't pull the image",
  hint: 'Check that the image and tag exist.',
  detail: 'Back-off pulling image "reg/app:9"',
  reason: 'ImagePullBackOff',
  containers: [
    {
      name: 'app',
      init: false,
      state: 'waiting',
      reason: 'ImagePullBackOff',
      message: null,
      exit_code: null,
      ready: false,
      restart_count: 2,
      image: 'reg/app:9',
    },
  ],
  conditions: [
    {
      type: 'Ready',
      status: 'False',
      reason: 'ContainersNotReady',
      message: null,
    },
    { type: 'PodScheduled', status: 'True', reason: null, message: null },
  ],
  events: [
    {
      type: 'Warning',
      reason: 'Failed',
      message: 'Failed to pull image "reg/app:9": not found',
      count: 3,
      last_seen: null,
    },
  ],
  ...over,
})

describe('PodDiagnosisModal', () => {
  it('shows a loading state, then the headline, hint, containers and events', async () => {
    let resolve!: (d: PodDiagnosis) => void
    const fetchDiagnosis = vi.fn(
      () => new Promise<PodDiagnosis>((r) => (resolve = r)),
    )
    render(
      <PodDiagnosisModal
        podName="acmeops-1"
        fetchDiagnosis={fetchDiagnosis}
        onClose={vi.fn()}
      />,
    )
    expect(screen.getByRole('status', { name: /loading/i })).toBeInTheDocument()
    resolve(diagnosis())
    expect(await screen.findByText("Can't pull the image")).toBeInTheDocument()
    expect(
      screen.getByText('Check that the image and tag exist.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Back-off pulling image "reg/app:9"'),
    ).toBeInTheDocument()
    const dialog = screen.getByRole('dialog', { name: /why acmeops-1/i })
    expect(dialog).toHaveTextContent('reg/app:9')
    expect(dialog).toHaveTextContent(
      'Failed to pull image "reg/app:9": not found',
    )
    expect(dialog).toHaveTextContent('×3')
  })

  it('lists only the conditions that are not met', async () => {
    render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={() => Promise.resolve(diagnosis())}
        onClose={vi.fn()}
      />,
    )
    await screen.findByText("Can't pull the image")
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.queryByText('PodScheduled')).toBeNull()
  })

  it('says so when Kubernetes has no events', async () => {
    render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={() => Promise.resolve(diagnosis({ events: [] }))}
        onClose={vi.fn()}
      />,
    )
    expect(await screen.findByText(/no recent events/i)).toBeInTheDocument()
  })

  it('shows an error and lets the user retry', async () => {
    const fetchDiagnosis = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(diagnosis())
    render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={fetchDiagnosis}
        onClose={vi.fn()}
      />,
    )
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /refresh/i }))
    expect(await screen.findByText("Can't pull the image")).toBeInTheDocument()
    expect(fetchDiagnosis).toHaveBeenCalledTimes(2)
  })

  it('closes on Escape and on the Close button', async () => {
    const onClose = vi.fn()
    render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={() => Promise.resolve(diagnosis())}
        onClose={onClose}
      />,
    )
    await screen.findByText("Can't pull the image")
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: /close/i }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('offers Ask Assistant only when asking is available, and passes the diagnosis along', async () => {
    const onAsk = vi.fn()
    const { unmount } = render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={() => Promise.resolve(diagnosis())}
        onClose={vi.fn()}
      />,
    )
    await screen.findByText("Can't pull the image")
    expect(screen.queryByRole('button', { name: /ask assistant/i })).toBeNull()
    unmount()

    render(
      <PodDiagnosisModal
        podName="p"
        fetchDiagnosis={() => Promise.resolve(diagnosis())}
        onClose={vi.fn()}
        onAsk={onAsk}
      />,
    )
    expect(screen.queryByRole('button', { name: /ask assistant/i })).toBeNull() // not before it loaded
    await screen.findByText("Can't pull the image")
    fireEvent.click(screen.getByRole('button', { name: /ask assistant/i }))
    expect(onAsk).toHaveBeenCalledWith(
      expect.objectContaining({ headline: "Can't pull the image" }),
    )
  })
})
