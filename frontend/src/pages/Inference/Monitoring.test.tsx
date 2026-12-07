import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import type {
  InferenceMonitoringRulesResponse,
  InferenceMonitoringSnapshot,
} from '@/types/domain'
import { ConfirmProvider } from '@/components/ConfirmDialog/ConfirmDialog'
import InferenceMonitoring from './Monitoring'

const mockGetInferenceMonitoring = vi.fn()
const mockGetInferenceMonitoringRules = vi.fn()
const mockUpdateInferenceMonitoringRules = vi.fn()
const mockGetInferenceMonitoringSummary = vi.fn()
const mockAcknowledgeInferenceMonitoringIssue = vi.fn()
let mockIsAdmin = true

vi.mock('@/services/api', () => ({
  getInferenceMonitoring: (...a: unknown[]) => mockGetInferenceMonitoring(...a),
  getInferenceMonitoringRules: (...a: unknown[]) =>
    mockGetInferenceMonitoringRules(...a),
  updateInferenceMonitoringRules: (...a: unknown[]) =>
    mockUpdateInferenceMonitoringRules(...a),
  getInferenceMonitoringSummary: (...a: unknown[]) =>
    mockGetInferenceMonitoringSummary(...a),
  acknowledgeInferenceMonitoringIssue: (...a: unknown[]) =>
    mockAcknowledgeInferenceMonitoringIssue(...a),
}))

vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

function snapshot(
  overrides: Partial<InferenceMonitoringSnapshot['models'][0]> = {},
): InferenceMonitoringSnapshot {
  return {
    sampled_at: new Date().toISOString(),
    cache_hit: false,
    models: [
      {
        name: 'gpt-oss-120b',
        namespace: 'inference',
        runtime: 'vllm_generate',
        health: 'healthy',
        health_detail: '1/1 ready',
        replicas_desired: 1,
        replicas_ready: 1,
        restarts: 0,
        gpu_resource: 'nvidia.com/gpu',
        gpu_count: 1,
        max_context_tokens: 32768,
        external_hostname: 'gpt-oss-120b.example',
        prompt_tps: 12.5,
        generation_tps: 42.3,
        requests_running: 2,
        requests_waiting: 0,
        gpu_cache_usage_pct_avg: 18.5,
        gpu_cache_usage_pct_max: 18.5,
        pods: [{ name: 'gpt-oss-120b-a', scrape_ok: true }],
        sampled_at: new Date().toISOString(),
        ...overrides,
      },
    ],
  }
}

function renderMonitoring() {
  return render(
    <ConfirmProvider>
      <InferenceMonitoring />
    </ConfirmProvider>,
  )
}

function emptySummary() {
  return {
    empty: true,
    total: 0,
    aborted: 0,
    worst_ttft_p95_ms: null,
    buckets: [],
  }
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
  })
}

function catalogRules(): InferenceMonitoringRulesResponse {
  return {
    email: '',
    smtp_configured: false,
    subscriptions: [],
    rules: [
      {
        key: 'high_ttft',
        label: 'Slow time to first token',
        description: 'Users wait too long for the first token.',
        unit: 'ms',
        comparison: 'above',
        enabled: false,
        threshold: 1000,
        default_enabled: false,
        default_threshold: 1000,
        min_threshold: 50,
        max_threshold: 120000,
      },
      {
        key: 'low_tps',
        label: 'Low tokens per second',
        description: 'The model is generating slowly while it has work in flight.',
        unit: 'tok/s',
        comparison: 'below',
        enabled: false,
        threshold: 10,
        default_enabled: false,
        default_threshold: 10,
        min_threshold: 0.1,
        max_threshold: 100000,
      },
      {
        key: 'queue_backlog',
        label: 'Requests queueing up',
        description: 'Requests are waiting for a slot instead of being served.',
        unit: 'requests',
        comparison: 'above',
        enabled: true,
        threshold: 8,
        default_enabled: true,
        default_threshold: 8,
        min_threshold: 1,
        max_threshold: 10000,
      },
    ],
  }
}

describe('InferenceMonitoring', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    mockIsAdmin = true
    mockGetInferenceMonitoring.mockReset()
    mockGetInferenceMonitoringRules.mockReset()
    mockUpdateInferenceMonitoringRules.mockReset()
    mockGetInferenceMonitoringSummary.mockReset()
    mockAcknowledgeInferenceMonitoringIssue.mockReset()
    mockGetInferenceMonitoringRules.mockResolvedValue(catalogRules())
    mockUpdateInferenceMonitoringRules.mockResolvedValue(catalogRules())
    mockGetInferenceMonitoringSummary.mockResolvedValue(emptySummary())
    window.localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('explains opt-in labels when no models are discovered', async () => {
    mockGetInferenceMonitoring.mockResolvedValue({
      sampled_at: new Date().toISOString(),
      cache_hit: false,
      models: [],
    })
    renderMonitoring()
    await flush()
    expect(screen.getByText('No serving models discovered')).toBeInTheDocument()
    expect(screen.getByText('weaverai.io/type=inference')).toBeInTheDocument()
    expect(
      screen.getByText('app.kubernetes.io/component=inference'),
    ).toBeInTheDocument()
  })

  it('renders health, max context, and generation TPS', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(0)
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.getByText('1/1')).toBeInTheDocument()
    expect(screen.queryByText('1/1 ready')).not.toBeInTheDocument()
    expect(screen.getByText('42.3')).toBeInTheDocument()
    expect(screen.getAllByText('Token/Sec').length).toBeGreaterThan(0)
    expect(screen.getByText('18.5%')).toBeInTheDocument()
    expect(screen.queryByText(/avg 18\.5%/)).not.toBeInTheDocument()
  })

  it('renders latency p95, sample-count gate, success rate, and KV tokens', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        ttft_p95_ms: 120,
        e2e_p95_ms: 1400,
        queue_wait_p95_ms: 8,
        latency_window_seconds: 60,
        latency_sample_count: 48,
        success_rate: 0.992,
        gpu_cache_usage_pct_avg: 18.5,
        gpu_cache_usage_pct_max: 20,
        kv_cache_tokens_used: 12000,
        kv_cache_tokens_total: 20000,
        kv_cache_gpu_blocks: 1250,
        kv_cache_block_size: 16,
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getByText('Response time')).toBeInTheDocument()
    expect(screen.getByText(/TTFT 120 ms/)).toBeInTheDocument()
    expect(screen.getByText(/e2e 1\.40 s/)).toBeInTheDocument()
    expect(screen.getByText(/queue 8\.0 ms/)).toBeInTheDocument()
    expect(screen.getByText(/~60s · 48 req/)).toBeInTheDocument()
    expect(screen.getByText('Success')).toBeInTheDocument()
    expect(screen.getByText('99.2%')).toBeInTheDocument()
    expect(screen.getByText('Memory for conversations')).toBeInTheDocument()
    expect(screen.getByText('avg 18.5% · max 20.0%')).toBeInTheDocument()
    expect(
      screen.getByText(
        new RegExp(
          `${(12000).toLocaleString()} of ${(20000).toLocaleString()} tokens in use`,
        ),
      ),
    ).toBeInTheDocument()
  })

  it('renders GPU VRAM used/total instead of GPU resource count', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        gpu_memory_used_mib: 130000,
        gpu_memory_total_mib: 140000,
        gpu: {
          node: 'gpu-node-1',
          index: 0,
          uuid: 'GPU-AAAA',
          name: 'NVIDIA H200',
          utilization_pct: 82,
          memory_used_mib: 130000,
          memory_total_mib: 140000,
        },
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getByText('GPU VRAM')).toBeInTheDocument()
    expect(
      screen.getByText(
        `${(130000).toLocaleString()} MiB / ${(140000).toLocaleString()} MiB`,
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('GPU 0 · NVIDIA H200')).toBeInTheDocument()
    expect(screen.getByText('Physical GPU utilization')).toBeInTheDocument()
    expect(screen.getByText('82%')).toBeInTheDocument()
    expect(screen.queryByText(/1 Ã— nvidia\.com\/gpu/)).not.toBeInTheDocument()
    expect(screen.getByText('No recent issues')).toBeInTheDocument()
  })

  it('shows GPU metrics unavailable when a GPU workload cannot be matched', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        gpu_resource: 'nvidia.com/gpu',
        gpu_count: 1,
        gpu: null,
        gpu_memory_used_mib: null,
        gpu_memory_total_mib: null,
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('GPU metrics unavailable').length).toBeGreaterThan(0)
    expect(screen.queryByText(/1 Ã— nvidia\.com\/gpu/)).not.toBeInTheDocument()
  })

  it('labels physical utilization when time-sliced and keeps KV separate', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        gpu_cache_usage_pct_avg: 17,
        gpu_cache_usage_pct_max: 17,
        gpu: {
          index: 1,
          name: 'NVIDIA H200',
          sharing_mode: 'time-slicing',
          utilization_pct: 31,
          memory_used_mib: 24000,
          memory_total_mib: 143771,
        },
        gpu_memory_used_mib: 24000,
        gpu_memory_total_mib: 143771,
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getByText(/Time-sliced/)).toBeInTheDocument()
    expect(screen.getByText('Physical GPU utilization')).toBeInTheDocument()
    expect(screen.getByText('31%')).toBeInTheDocument()
    expect(screen.getByText('Memory for conversations')).toBeInTheDocument()
    expect(screen.getByText('17.0%')).toBeInTheDocument()
    expect(screen.getByText('GPU 1 · NVIDIA H200')).toBeInTheDocument()
  })
  it('renders a past performance issue when looking back', async () => {
    const started = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString()
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        performance_issue: {
          kind: 'oom',
          summary: 'Pod ran out of memory (OOMKilled)',
          started_at: started,
          ended_at: started,
          ongoing: false,
        },
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getByText('No recent issues')).toBeInTheDocument()
    expect(screen.getAllByText('Problems').length).toBeGreaterThan(0)
    expect(
      screen.queryByText(
        /Error 2h ago — Pod ran out of memory \(OOMKilled\)/,
      ),
    ).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '6h' }))
    expect(
      screen.getByText(
        /Error 2h ago — Pod ran out of memory \(OOMKilled\)/,
      ),
    ).toBeInTheDocument()
  })

  it('renders every performance issue on the card', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        performance_issues: [
          {
            kind: 'oom',
            summary: 'Pod ran out of memory (OOMKilled)',
            started_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
            ended_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
            ongoing: false,
          },
          {
            kind: 'queue_backlog',
            summary: '12 requests waiting in the queue',
            started_at: new Date().toISOString(),
            ongoing: true,
          },
        ],
      }),
    )
    renderMonitoring()
    await flush()
    expect(
      screen.getByText('Warning — 12 requests waiting in the queue'),
    ).toBeInTheDocument()
    expect(
      screen.queryByText(
        /Error 2h ago — Pod ran out of memory \(OOMKilled\)/,
      ),
    ).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '6h' }))
    expect(
      screen.getByText(
        /Error 2h ago — Pod ran out of memory \(OOMKilled\)/,
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Warning — 12 requests waiting in the queue'),
    ).toBeInTheDocument()
  })

  it('renders a serving warning while pods stay Ready', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        performance_issue: {
          kind: 'queue_backlog',
          summary: '12 requests waiting in the queue',
          started_at: new Date().toISOString(),
          ongoing: true,
        },
      }),
    )
    renderMonitoring()
    await flush()
    expect(
      screen.getByText('Warning — 12 requests waiting in the queue'),
    ).toBeInTheDocument()
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.queryByText(/^healthy$/)).not.toBeInTheDocument()
  })

  it('shows collecting when latency sample count is below the p95 gate', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        ttft_p95_ms: null,
        e2e_p95_ms: null,
        queue_wait_p95_ms: null,
        latency_window_seconds: 5,
        latency_sample_count: 4,
        success_rate: null,
        kv_cache_tokens_used: null,
        kv_cache_tokens_total: null,
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('collecting').length).toBeGreaterThan(0)
    expect(screen.getByText(/~5\.0s · 4 req/)).toBeInTheDocument()
    expect(screen.queryByText(/TTFT \d/)).not.toBeInTheDocument()
  })

  it('labels embed models as Token/Sec', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        name: 'bge-m3',
        runtime: 'vllm_embed',
        generation_tps: null,
        prompt_tps: 80,
        max_context_tokens: 8192,
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('bge-m3').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Token/Sec').length).toBeGreaterThan(0)
    expect(screen.getByText('80.0')).toBeInTheDocument()
    expect(screen.queryByText('Generation TPS')).not.toBeInTheDocument()
    expect(screen.queryByText('Input tok/s')).not.toBeInTheDocument()
  })

  it('keeps the last snapshot when a later poll fails', async () => {
    mockGetInferenceMonitoring
      .mockResolvedValueOnce(snapshot())
      .mockRejectedValueOnce(new Error('network'))
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(0)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(0)
    expect(screen.getByText('Ready')).toBeInTheDocument()
  })

  it('clears the poll interval on unmount', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(snapshot({}))
    const { unmount } = renderMonitoring()
    await flush()
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(0)
    const calls = mockGetInferenceMonitoring.mock.calls.length
    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000)
    })
    expect(mockGetInferenceMonitoring.mock.calls.length).toBe(calls)
  })

  it('shows a scrape failure on the Performance row', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        pods: [
          {
            name: 'gpt-oss-120b-a',
            scrape_ok: false,
            scrape_error: 'timeout',
          },
        ],
      }),
    )
    renderMonitoring()
    await flush()
    expect(
      screen.getByText('Warning — Could not read serving metrics (timed out)'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Last scrape/)).not.toBeInTheDocument()
    expect(screen.getByText(/Live/)).toBeInTheDocument()
  })

  it('puts look back on the page header and shows history values for a range', async () => {
    const now = Date.now()
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        history: [12, 18, 22, 19, 24].map((kv, index) => ({
          sampled_at: new Date(now - (4 - index) * 60_000).toISOString(),
          generation_tps: 40 + index,
          gpu_cache_usage_pct: kv,
          gpu_memory_used_mib: 20 + index,
          ttft_p95_ms: 100 + index * 10,
          success_rate: 0.99,
        })),
      }),
    )
    renderMonitoring()
    await flush()
    expect(screen.getAllByRole('group', { name: 'Look back' })).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Now' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '6h' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '1d' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '2d' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '5d' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '7d' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Custom' })).toBeInTheDocument()
    expect(screen.queryByRole('slider', { name: 'Time in this window' })).not.toBeInTheDocument()
    expect(screen.getByText('42.3')).toBeInTheDocument()
    expect(screen.getByText('18.5%')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Token/Sec 44.0' })).toBeInTheDocument()
    expect(
      screen.getByRole('img', { name: 'Memory for conversations 24.0%' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Response time 140 ms' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'GPU VRAM 24 MiB' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '6h' }))
    expect(screen.queryByRole('slider', { name: 'Time in this window' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Now ·/)).not.toBeInTheDocument()
    expect(screen.getAllByText('44.0').length).toBeGreaterThan(0)
    expect(screen.getAllByText('24.0%').length).toBeGreaterThan(0)
    expect(screen.getByText(/TTFT 140 ms/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Custom' }))
    expect(screen.getByLabelText('Custom from')).toBeInTheDocument()
    expect(screen.getByLabelText('Custom to')).toBeInTheDocument()
  })

  it('does not fetch alert rules until the window opens', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    renderMonitoring()
    await flush()
    expect(screen.getByRole('button', { name: 'Alert rules' })).toBeInTheDocument()
    expect(mockGetInferenceMonitoringRules).not.toHaveBeenCalled()
  })

  it('hides the alert rules button from viewers', async () => {
    mockIsAdmin = false
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    renderMonitoring()
    await flush()
    expect(screen.queryByRole('button', { name: 'Alert rules' })).not.toBeInTheDocument()
  })

  it('filters overview cards with model checkboxes', async () => {
    const first = snapshot().models[0]
    mockGetInferenceMonitoring.mockResolvedValue({
      sampled_at: new Date().toISOString(),
      cache_hit: false,
      models: [
        first,
        {
          ...first,
          name: 'tiny-dev',
          external_hostname: 'tiny-dev.example',
        },
      ],
    })
    renderMonitoring()
    await flush()
    expect(screen.getByRole('group', { name: 'Models to show' })).toBeInTheDocument()
    expect(screen.getAllByTestId('monitor-card')).toHaveLength(2)
    fireEvent.click(screen.getByRole('checkbox', { name: 'tiny-dev' }))
    expect(screen.getAllByTestId('monitor-card')).toHaveLength(1)
    expect(screen.getByRole('heading', { name: 'gpt-oss-120b' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'tiny-dev' })).not.toBeInTheDocument()
  })

  it('lists recommended bottleneck rules and saves picks', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    renderMonitoring()
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Alert rules' }))
    await flush()
    expect(mockGetInferenceMonitoringRules).toHaveBeenCalledTimes(1)
    expect(screen.getAllByText('Slow time to first token').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Low tokens per second').length).toBeGreaterThan(0)
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(1)
    fireEvent.change(screen.getByLabelText('Alert email'), {
      target: { value: 'ops@example.com' },
    })
    fireEvent.click(screen.getByRole('checkbox', { name: /Slow time to first token/ }))
    fireEvent.change(screen.getByLabelText('Low tokens per second threshold'), {
      target: { value: '25' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await flush()
    expect(mockUpdateInferenceMonitoringRules).toHaveBeenCalledWith({
      email: 'ops@example.com',
      subscriptions: [
        {
          namespace: 'inference',
          name: 'gpt-oss-120b',
          rule_keys: ['queue_backlog', 'high_ttft'],
        },
      ],
      rules: [
        { key: 'high_ttft', enabled: false, threshold: 1000 },
        { key: 'low_tps', enabled: false, threshold: 25 },
        { key: 'queue_backlog', enabled: true, threshold: 8 },
      ],
    })
  })

  it('acknowledges an ongoing issue without hiding it', async () => {
    const issue = {
      id: 42,
      kind: 'queue_backlog',
      summary: '12 requests waiting in the queue',
      started_at: new Date().toISOString(),
      ongoing: true,
    }
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({ performance_issues: [issue] }),
    )
    mockAcknowledgeInferenceMonitoringIssue.mockResolvedValue({
      ...issue,
      acknowledged_at: new Date().toISOString(),
      acknowledged_by: 'admin',
    })
    renderMonitoring()
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Acknowledge' }))
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Enter' })
    })
    await flush()
    expect(mockAcknowledgeInferenceMonitoringIssue).toHaveBeenCalledWith(42)
    expect(screen.getByText(/Acknowledged by admin/)).toBeInTheDocument()
    expect(
      screen.getByText('Warning — 12 requests waiting in the queue'),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Acknowledge' }),
    ).not.toBeInTheDocument()
  })

  it('hides Acknowledge from viewers', async () => {
    mockIsAdmin = false
    mockGetInferenceMonitoring.mockResolvedValue(
      snapshot({
        performance_issues: [
          {
            id: 7,
            kind: 'queue_backlog',
            summary: '12 requests waiting in the queue',
            started_at: new Date().toISOString(),
            ongoing: true,
          },
        ],
      }),
    )
    renderMonitoring()
    await flush()
    expect(
      screen.getByText('Warning — 12 requests waiting in the queue'),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Acknowledge' }),
    ).not.toBeInTheDocument()
  })

  it('resumes live updates after repeated poll failures', async () => {
    mockGetInferenceMonitoring
      .mockResolvedValueOnce(snapshot())
      .mockRejectedValue(new Error('network'))
    renderMonitoring()
    await flush()
    expect(screen.getAllByText('gpt-oss-120b').length).toBeGreaterThan(0)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000)
    })
    expect(
      screen.getByRole('button', { name: 'Resume live updates' }),
    ).toBeInTheDocument()
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    fireEvent.click(screen.getByRole('button', { name: 'Resume live updates' }))
    await flush()
    expect(
      screen.queryByRole('button', { name: 'Resume live updates' }),
    ).not.toBeInTheDocument()
    expect(screen.getByText(/Live/)).toBeInTheDocument()
  })

  it('requests headline hours from the shared look-back range', async () => {
    mockGetInferenceMonitoring.mockResolvedValue(snapshot())
    renderMonitoring()
    await flush()
    expect(mockGetInferenceMonitoringSummary).toHaveBeenCalledWith(6)
    fireEvent.click(screen.getByRole('button', { name: '1d' }))
    await flush()
    expect(mockGetInferenceMonitoringSummary).toHaveBeenCalledWith(24)
  })

  it('filters models with search and empty-match copy', async () => {
    const first = snapshot().models[0]
    mockGetInferenceMonitoring.mockResolvedValue({
      sampled_at: new Date().toISOString(),
      cache_hit: false,
      models: [
        first,
        {
          ...first,
          name: 'tiny-dev',
          external_hostname: 'tiny-dev.example',
        },
      ],
    })
    renderMonitoring()
    await flush()
    expect(screen.getByRole('button', { name: 'All' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'None' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Problems' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Healthy' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Search models'), {
      target: { value: 'nope' },
    })
    expect(screen.getByText(/No models match/)).toBeInTheDocument()
    expect(screen.queryByText('No serving models discovered')).not.toBeInTheDocument()
  })
})
