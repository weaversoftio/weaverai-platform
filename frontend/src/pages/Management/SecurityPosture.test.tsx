import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import SecurityPosture, { NETPROBE_POLL_MS } from './SecurityPosture'
import * as api from '../../services/api'
import type {
  ConnectivityRun,
  PostureFinding,
  PostureReport,
} from '../../services/api'

const h = vi.hoisted(() => ({ confirm: vi.fn() }))

vi.mock('../../services/api', () => ({
  getSecurityPosture: vi.fn(),
  acceptPostureRisk: vi.fn(),
  unacceptPostureRisk: vi.fn(),
  startConnectivityTest: vi.fn(),
  getConnectivityTest: vi.fn(),
}))
vi.mock('../../components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => h.confirm,
}))

const mocked = vi.mocked(api)

const finding = (over: Partial<PostureFinding> = {}): PostureFinding => ({
  fingerprint: '0123456789abcdef',
  check: 'rbac-secrets-access',
  area: 'permissions',
  severity: 'HIGH',
  title: 'ServiceAccount can read every Secret in the cluster',
  resource: { kind: 'ServiceAccount', namespace: 'apps', name: 'reader' },
  detail: 'ClusterRoleBinding/reader → ClusterRole/reader: get,list secrets',
  remediation: 'Bind a Role in one namespace instead.',
  accepted: false,
  accepted_reason: null,
  ...over,
})

const privileged = finding({
  fingerprint: 'aaaaaaaaaaaaaaaa',
  check: 'pod-privileged',
  area: 'workloads',
  severity: 'CRITICAL',
  title: 'Container runs privileged',
  resource: { kind: 'Deployment', namespace: 'ml', name: 'vllm' },
  detail: 'containers: server',
  remediation: 'Set privileged: false.',
})

const exposed = finding({
  fingerprint: 'bbbbbbbbbbbbbbbb',
  check: 'svc-external',
  area: 'exposure',
  severity: 'MEDIUM',
  title: 'Service is reachable from outside the cluster',
  resource: { kind: 'Service', namespace: 'apps', name: 'web' },
  detail: 'type LoadBalancer, port 80',
  remediation: 'Use ClusterIP and an Ingress.',
})

const acceptedOne = finding({
  fingerprint: 'cccccccccccccccc',
  check: 'rbac-cluster-admin',
  severity: 'CRITICAL',
  title: 'ServiceAccount is cluster-admin',
  resource: { kind: 'ServiceAccount', namespace: 'platform', name: 'backend' },
  accepted: true,
  accepted_reason: 'the platform needs this',
})

const report = (
  findings: PostureFinding[] = [privileged, finding(), exposed],
  over: Partial<PostureReport> = {},
): PostureReport => {
  const open = findings.filter((f) => !f.accepted)
  const count = (pred: (f: PostureFinding) => boolean) =>
    open.filter(pred).length
  return {
    generated_at: '2026-11-03T10:00:00',
    cluster_connected: true,
    summary: {
      critical: count((f) => f.severity === 'CRITICAL'),
      high: count((f) => f.severity === 'HIGH'),
      medium: count((f) => f.severity === 'MEDIUM'),
      low: count((f) => f.severity === 'LOW'),
      accepted: findings.length - open.length,
    },
    areas: {
      permissions: count((f) => f.area === 'permissions'),
      workloads: count((f) => f.area === 'workloads'),
      exposure: count((f) => f.area === 'exposure'),
      network: count((f) => f.area === 'network'),
    },
    findings,
    ...over,
  }
}

const runningRun = (): ConnectivityRun => ({
  id: 7,
  status: 'running',
  started_at: '2026-11-03T10:00:00',
  finished_at: null,
  error: null,
  enforcement: null,
  results: [],
})

const completedRun = (
  over: Partial<ConnectivityRun> = {},
): ConnectivityRun => ({
  id: 7,
  status: 'completed',
  started_at: '2026-11-03T10:00:00',
  finished_at: '2026-11-03T10:02:00',
  error: null,
  enforcement: { verdict: 'enforced', detail: 'Default-deny blocked traffic.' },
  results: [
    {
      target: 'svc/apps/web:80',
      namespace: 'apps',
      service: 'web',
      port: 80,
      reachable: true,
      expected: 'allowed',
      verdict: 'ok',
      finding_severity: 'MEDIUM',
    },
    {
      target: 'svc/ml/vllm:8000',
      namespace: 'ml',
      service: 'vllm',
      port: 8000,
      reachable: true,
      expected: 'blocked',
      verdict: 'leak',
      finding_severity: 'CRITICAL',
    },
  ],
  ...over,
})

const conflict = (detail: string) =>
  Object.assign(new Error('conflict'), {
    isAxiosError: true,
    response: { status: 409, data: { detail } },
  })

const findingList = () => screen.findByRole('list', { name: 'Findings' })

const titles = (list: HTMLElement) =>
  within(list)
    .getAllByRole('listitem')
    .map((li) => li.querySelector('.posture-title')?.textContent)

beforeEach(() => {
  vi.clearAllMocks()
  h.confirm.mockResolvedValue(true)
  mocked.getSecurityPosture.mockResolvedValue(report())
  mocked.getConnectivityTest.mockResolvedValue(null)
  mocked.acceptPostureRisk.mockResolvedValue(undefined)
  mocked.unacceptPostureRisk.mockResolvedValue(undefined)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('findings', () => {
  it('renders findings with resource, detail and remediation', async () => {
    render(<SecurityPosture />)
    const list = await findingList()
    expect(titles(list)).toEqual([
      'Container runs privileged',
      'ServiceAccount can read every Secret in the cluster',
      'Service is reachable from outside the cluster',
    ])
    expect(within(list).getByText('Deployment ml/vllm')).toBeTruthy()
    expect(within(list).getByText('Set privileged: false.')).toBeTruthy()
    expect(within(list).getByText('containers: server')).toBeTruthy()
    expect(mocked.getSecurityPosture).toHaveBeenCalledWith(false)
  })

  it('filters by area chip, and the chip shows the count', async () => {
    render(<SecurityPosture />)
    await findingList()
    const workloads = screen.getByRole('button', { name: /Workloads\s*1/ })
    fireEvent.click(workloads)
    expect(workloads.getAttribute('aria-pressed')).toBe('true')
    expect(titles(screen.getByRole('list', { name: 'Findings' }))).toEqual([
      'Container runs privileged',
    ])
    // Clicking again clears the filter.
    fireEvent.click(workloads)
    expect(
      within(screen.getByRole('list', { name: 'Findings' })).getAllByRole(
        'listitem',
      ),
    ).toHaveLength(3)
  })

  it('filters by severity and search', async () => {
    render(<SecurityPosture />)
    await findingList()
    const sev = screen.getByRole('group', { name: 'Filter by severity' })
    fireEvent.click(within(sev).getByRole('button', { name: 'Medium' }))
    expect(titles(screen.getByRole('list', { name: 'Findings' }))).toEqual([
      'Service is reachable from outside the cluster',
    ])
    fireEvent.click(within(sev).getByRole('button', { name: 'All' }))
    fireEvent.change(
      screen.getByRole('searchbox', { name: 'Search findings' }),
      {
        target: { value: 'vllm' },
      },
    )
    expect(titles(screen.getByRole('list', { name: 'Findings' }))).toEqual([
      'Container runs privileged',
    ])
  })

  it('reloads with system namespaces when the toggle is on', async () => {
    render(<SecurityPosture />)
    await findingList()
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Include system namespaces' }),
    )
    await waitFor(() =>
      expect(mocked.getSecurityPosture).toHaveBeenLastCalledWith(true),
    )
  })

  it('accepts a risk with a reason and refreshes', async () => {
    render(<SecurityPosture />)
    await findingList()
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Accept risk: Container runs privileged',
      }),
    )
    const form = screen.getByRole('form', {
      name: 'Accept risk: Container runs privileged',
    })
    // Empty reason is rejected client-side.
    fireEvent.click(within(form).getByRole('button', { name: 'Accept' }))
    expect(within(form).getByRole('alert').textContent).toBe('Enter a reason.')
    expect(mocked.acceptPostureRisk).not.toHaveBeenCalled()

    fireEvent.change(within(form).getByLabelText('Why is this risk OK?'), {
      target: { value: '  GPU driver needs it  ' },
    })
    fireEvent.click(within(form).getByRole('button', { name: 'Accept' }))
    await waitFor(() =>
      expect(mocked.acceptPostureRisk).toHaveBeenCalledWith(
        'aaaaaaaaaaaaaaaa',
        'GPU driver needs it',
      ),
    )
    await waitFor(() =>
      expect(mocked.getSecurityPosture).toHaveBeenCalledTimes(2),
    )
    await waitFor(() =>
      expect(
        screen.queryByRole('form', {
          name: 'Accept risk: Container runs privileged',
        }),
      ).toBeNull(),
    )
  })

  it('hides accepted risks until Show accepted, then un-accepts', async () => {
    mocked.getSecurityPosture.mockResolvedValue(
      report([privileged, acceptedOne]),
    )
    render(<SecurityPosture />)
    const list = await findingList()
    expect(titles(list)).toEqual(['Container runs privileged'])

    fireEvent.click(screen.getByRole('checkbox', { name: /Show accepted/ }))
    const shown = screen.getByRole('list', { name: 'Findings' })
    expect(titles(shown)).toContain('ServiceAccount is cluster-admin')
    expect(
      within(shown).getByText('Accepted: the platform needs this'),
    ).toBeTruthy()

    fireEvent.click(
      screen.getByRole('button', {
        name: 'Un-accept ServiceAccount is cluster-admin',
      }),
    )
    await waitFor(() =>
      expect(mocked.unacceptPostureRisk).toHaveBeenCalledWith(
        'cccccccccccccccc',
      ),
    )
    await waitFor(() =>
      expect(mocked.getSecurityPosture).toHaveBeenCalledTimes(2),
    )
  })

  it('shows the no-cluster state', async () => {
    mocked.getSecurityPosture.mockResolvedValue(
      report([], { cluster_connected: false }),
    )
    render(<SecurityPosture />)
    expect(
      await screen.findByText(
        'Connect a cluster to check its permissions and isolation.',
      ),
    ).toBeTruthy()
    expect(
      screen.queryByRole('button', { name: 'Run connectivity test' }),
    ).toBeNull()
  })

  it('shows an error with retry', async () => {
    mocked.getSecurityPosture.mockRejectedValueOnce(
      Object.assign(new Error('boom'), {
        isAxiosError: true,
        response: { status: 500, data: { detail: 'Cluster API timed out' } },
      }),
    )
    render(<SecurityPosture />)
    expect((await screen.findByRole('alert')).textContent).toContain(
      'Cluster API timed out',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await findingList()
  })
})

describe('network isolation test', () => {
  it('confirms, polls while running, then shows results with leaks first', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mocked.startConnectivityTest.mockResolvedValue({ run_id: 7 })
    mocked.getConnectivityTest
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(runningRun())
      .mockResolvedValue(completedRun())

    const { unmount } = render(<SecurityPosture />)
    expect(await screen.findByText('Not run yet.')).toBeTruthy()

    fireEvent.click(
      screen.getByRole('button', { name: 'Run connectivity test' }),
    )
    await waitFor(() => expect(h.confirm).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/Running…/)).toBeTruthy()
    expect(mocked.startConnectivityTest).toHaveBeenCalledTimes(1)
    expect(
      (
        screen.getByRole('button', {
          name: 'Run connectivity test',
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(NETPROBE_POLL_MS)
    })
    expect(await screen.findByText('Enforced')).toBeTruthy()
    const rows = screen.getAllByRole('row').slice(1)
    expect(rows[0].textContent).toContain('svc/ml/vllm:8000')
    expect(rows[0].textContent).toContain('Leak')
    expect(rows[1].textContent).toContain('svc/apps/web:80')
    // Finishing reloads the findings.
    await waitFor(() =>
      expect(mocked.getSecurityPosture).toHaveBeenCalledTimes(2),
    )

    // Polling stopped once the run completed, and nothing runs after unmount.
    const calls = mocked.getConnectivityTest.mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(NETPROBE_POLL_MS * 3)
    })
    expect(mocked.getConnectivityTest).toHaveBeenCalledTimes(calls)
    unmount()
  })

  it('stops polling on unmount', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mocked.getConnectivityTest.mockResolvedValue(runningRun())
    const { unmount } = render(<SecurityPosture />)
    await screen.findByText(/Running…/)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(NETPROBE_POLL_MS)
    })
    const calls = mocked.getConnectivityTest.mock.calls.length
    expect(calls).toBeGreaterThanOrEqual(2)
    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(NETPROBE_POLL_MS * 3)
    })
    expect(mocked.getConnectivityTest).toHaveBeenCalledTimes(calls)
  })

  it('does nothing when the confirm is cancelled', async () => {
    h.confirm.mockResolvedValue(false)
    render(<SecurityPosture />)
    await screen.findByText('Not run yet.')
    fireEvent.click(
      screen.getByRole('button', { name: 'Run connectivity test' }),
    )
    await waitFor(() => expect(h.confirm).toHaveBeenCalled())
    expect(mocked.startConnectivityTest).not.toHaveBeenCalled()
  })

  it('shows the NOT enforced banner', async () => {
    mocked.getConnectivityTest.mockResolvedValue(
      completedRun({
        enforcement: {
          verdict: 'not_enforced',
          detail: 'Traffic got through a default-deny policy.',
        },
      }),
    )
    render(<SecurityPosture />)
    const label = await screen.findByText('NOT enforced')
    const banner = label.closest('.posture-verdict') as HTMLElement
    expect(banner.className).toContain('posture-verdict--not_enforced')
    expect(banner.textContent).toContain(
      'Traffic got through a default-deny policy.',
    )
  })

  it('shows the inconclusive banner', async () => {
    mocked.getConnectivityTest.mockResolvedValue(
      completedRun({
        enforcement: {
          verdict: 'inconclusive',
          detail: 'The baseline connection failed.',
        },
        results: [],
      }),
    )
    render(<SecurityPosture />)
    const label = await screen.findByText('Inconclusive')
    const banner = label.closest('.posture-verdict') as HTMLElement
    expect(banner.className).toContain('posture-verdict--inconclusive')
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says so when a test is already running (409)', async () => {
    mocked.getConnectivityTest
      .mockResolvedValueOnce(null)
      .mockResolvedValue(runningRun())
    mocked.startConnectivityTest.mockRejectedValue(
      conflict('A connectivity test is already running.'),
    )
    render(<SecurityPosture />)
    await screen.findByText('Not run yet.')
    fireEvent.click(
      screen.getByRole('button', { name: 'Run connectivity test' }),
    )
    expect(await screen.findByText('A test is already running.')).toBeTruthy()
    expect(await screen.findByText(/Running…/)).toBeTruthy()
  })
})
