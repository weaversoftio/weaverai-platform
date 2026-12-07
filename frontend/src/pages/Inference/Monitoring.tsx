import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react'
import axios from 'axios'
import { useAuth } from '@/auth/AuthContext'
import {
  getInferenceMonitoring,
  getInferenceMonitoringRules,
  updateInferenceMonitoringRules,
  getInferenceMonitoringSummary,
  acknowledgeInferenceMonitoringIssue,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import InfoTooltip from '@/components/Tooltip/InfoTooltip'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import type {
  InferenceMetricPoint,
  InferenceModelIssue,
  InferenceModelMetrics,
  InferenceMonitoringHealth,
  InferenceMonitoringRule,
  InferenceMonitoringSnapshot,
  InferenceMonitoringSubscription,
  InferenceMonitoringSummary,
  InferencePodMetrics,
} from '@/types/domain'
import '../Cluster/Page.css'
import './Inference.css'

const POLL_INTERVAL = 5000
const MAX_POLL_FAILURES = 3

const NOW_GRAPH_HOURS = 6

const PREVIEW_NAMES = ['tiny-dev', 'gpt-oss-120b', 'llama-8b', 'embed-large']

function previewCardCount(): number {
  if (typeof window === 'undefined') return 0
  const raw = new URLSearchParams(window.location.search).get('preview')
  const count = Number(raw)
  if (!Number.isFinite(count) || count < 2) return 0
  return Math.min(8, Math.floor(count))
}

function withPreviewCards(
  models: InferenceModelMetrics[],
  count: number,
): InferenceModelMetrics[] {
  if (count < 2 || !models.length) return models
  return Array.from({ length: count }, (_, index) => {
    const source = models[index % models.length]
    return {
      ...source,
      name: PREVIEW_NAMES[index] || `${source.name}-${index + 1}`,
    }
  })
}

const HIDDEN_MODELS_KEY = 'weaverai.monitoring.hidden-models'

function modelSubKey(namespace: string, name: string): string {
  return `${namespace}/${name}`
}

function readHiddenModels(): Set<string> {
  try {
    const raw = window.localStorage.getItem(HIDDEN_MODELS_KEY)
    if (!raw) return new Set()
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(
      parsed.filter((item): item is string => typeof item === 'string'),
    )
  } catch {
    return new Set()
  }
}

function writeHiddenModels(hidden: Set<string>) {
  window.localStorage.setItem(HIDDEN_MODELS_KEY, JSON.stringify([...hidden]))
}

function pruneHiddenModels(
  hidden: Set<string>,
  models: InferenceModelMetrics[],
): Set<string> {
  if (!models.length) return hidden
  const valid = new Set(
    models.map((model) => modelSubKey(model.namespace, model.name)),
  )
  const next = new Set([...hidden].filter((key) => valid.has(key)))
  if (next.size === hidden.size) return hidden
  writeHiddenModels(next)
  return next
}

const LOOKBACK_CHIPS: { id: string; hours: number | null; label: string }[] = [
  { id: 'now', hours: 0, label: 'Now' },
  { id: '6h', hours: 6, label: '6h' },
  { id: '1d', hours: 24, label: '1d' },
  { id: '2d', hours: 48, label: '2d' },
  { id: '5d', hours: 120, label: '5d' },
  { id: '7d', hours: 168, label: '7d' },
  { id: 'custom', hours: null, label: 'Custom' },
]

const RUNTIME_LABEL: Record<string, string> = {
  vllm_generate: 'vLLM',
  vllm_embed: 'vLLM embed',
  whisper: 'Whisper',
  llama_cpp: 'llama.cpp',
  unknown: 'Unknown',
}

function formatTps(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—'
  if (Math.abs(value) >= 100) return value.toFixed(0)
  return value.toFixed(1)
}

function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms)) return '—'
  if (ms >= 1000) {
    const seconds = ms / 1000
    return `${seconds >= 10 ? seconds.toFixed(1) : seconds.toFixed(2)} s`
  }
  if (ms >= 10) return `${Math.round(ms)} ms`
  return `${ms.toFixed(ms < 1 ? 2 : 1)} ms`
}

function latencyParts(model: InferenceModelMetrics): string[] {
  const parts: string[] = []
  if (model.ttft_p95_ms != null)
    parts.push(`TTFT ${formatDurationMs(model.ttft_p95_ms)}`)
  if (model.e2e_p95_ms != null)
    parts.push(`e2e ${formatDurationMs(model.e2e_p95_ms)}`)
  if (model.queue_wait_p95_ms != null) {
    parts.push(`queue ${formatDurationMs(model.queue_wait_p95_ms)}`)
  }
  return parts
}

function formatLatency(model: InferenceModelMetrics): string {
  const parts = latencyParts(model)
  if (parts.length) return parts.join(' · ')
  if ((model.latency_sample_count ?? 0) > 0) return 'collecting'
  return '—'
}

function formatLatencyWindow(model: InferenceModelMetrics): string | null {
  const seconds = model.latency_window_seconds
  const count = model.latency_sample_count
  if (seconds == null && count == null) return null
  const windowLabel =
    seconds == null
      ? null
      : seconds >= 10
        ? `~${Math.round(seconds)}s`
        : `~${seconds.toFixed(1)}s`
  const countLabel = count == null ? null : `${count} req`
  return [windowLabel, countLabel].filter(Boolean).join(' · ')
}

function formatKvOccupancy(model: InferenceModelMetrics): string {
  const avg = model.gpu_cache_usage_pct_avg
  const max = model.gpu_cache_usage_pct_max
  if (avg == null && max == null) return '—'
  if (avg == null) return `${max?.toFixed(1)}%`
  if (max == null || Math.abs(max - avg) < 0.05) {
    return `${avg.toFixed(1)}%`
  }
  return `avg ${avg.toFixed(1)}% · max ${max.toFixed(1)}%`
}

function formatKvSize(model: InferenceModelMetrics): string | null {
  if (model.kv_cache_tokens_total == null) return null
  const used =
    model.kv_cache_tokens_used == null
      ? '—'
      : model.kv_cache_tokens_used.toLocaleString()
  const total = model.kv_cache_tokens_total.toLocaleString()
  return `${used} of ${total} tokens in use`
}

function formatMib(value: number): string {
  if (!Number.isFinite(value)) return '—'
  const rounded =
    Math.abs(value) >= 10 ? Math.round(value) : Math.round(value * 10) / 10
  return rounded.toLocaleString()
}

/** Full MiB used / total for this model's physical GPU; never truncates. */
function isGpuWorkload(model: InferenceModelMetrics): boolean {
  if (model.gpu != null) return true
  if (model.gpu_resource) return true
  if (model.gpu_count != null && model.gpu_count > 0) return true
  return false
}

function formatGpuIdentity(model: InferenceModelMetrics): string | null {
  const gpu = model.gpu
  if (!gpu) return null
  const parts: string[] = []
  if (gpu.index != null) parts.push(`GPU ${gpu.index}`)
  if (gpu.name) parts.push(gpu.name)
  if (!parts.length && gpu.uuid) parts.push(gpu.uuid)
  return parts.length ? parts.join(' · ') : null
}

function formatGpuUtil(model: InferenceModelMetrics): string {
  const pct = model.gpu?.utilization_pct
  if (pct == null || !Number.isFinite(pct)) return '—'
  return `${Math.round(pct)}%`
}

function formatVram(model: InferenceModelMetrics): string {
  const usedMib = model.gpu?.memory_used_mib ?? model.gpu_memory_used_mib
  const totalMib = model.gpu?.memory_total_mib ?? model.gpu_memory_total_mib
  if (usedMib == null && totalMib == null) {
    if (isGpuWorkload(model) && !model.gpu) return 'GPU metrics unavailable'
    return '—'
  }
  const used =
    usedMib == null ? '—' : `${formatMib(usedMib)} MiB`
  const total =
    totalMib == null ? '—' : `${formatMib(totalMib)} MiB`
  return `${used} / ${total}`
}

function relativeTime(iso: string | undefined): string {
  if (!iso) return ''
  const then = Date.parse(iso)
  if (!Number.isFinite(then)) return ''
  const seconds = Math.max(0, Math.round((Date.now() - then) / 1000))
  if (seconds < 10) return 'just now'
  if (seconds < 60) return `${seconds}s ago`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 48) return `${hours}h ago`
  return `${Math.floor(hours / 24)}d ago`
}

const ERROR_ISSUE_KINDS = new Set(['oom', 'crash', 'unhealthy'])

function issueSeverity(kind: string): 'error' | 'warning' {
  return ERROR_ISSUE_KINDS.has(kind) ? 'error' : 'warning'
}

function formatIssue(issue: InferenceModelIssue): string {
  const when = relativeTime(issue.started_at)
  const prefix = issueSeverity(issue.kind) === 'error' ? 'Error' : 'Warning'
  if (issue.ongoing) {
    return `${prefix} — ${issue.summary}`
  }
  return when
    ? `${prefix} ${when} — ${issue.summary}`
    : `${prefix} — ${issue.summary}`
}

function healthLabel(health: InferenceMonitoringHealth): string {
  if (health === 'healthy') return 'Ready'
  return health
}

function healthClass(health: InferenceMonitoringHealth): string {
  return `inference-health-badge inference-health-${health}`
}

function humanizeScrapeReason(reason: string): string {
  if (reason === 'timeout' || reason === 'deadline_exceeded') return 'timed out'
  if (reason === 'auth_required') return 'not authorized'
  if (reason.startsWith('http_')) return `HTTP ${reason.slice(5)}`
  return reason.replace(/_/g, ' ')
}

function scrapeFailureSummary(pods: InferencePodMetrics[]): string | null {
  const failed = pods.filter((pod) => !pod.scrape_ok)
  if (!failed.length) return null
  const raw =
    failed[0].metrics_unavailable || failed[0].scrape_error || 'unavailable'
  const reason = humanizeScrapeReason(raw)
  if (failed.length === 1) return `Could not read serving metrics (${reason})`
  return `Could not read serving metrics on ${failed.length} pods (${reason})`
}

type PerformanceLine = {
  severity: 'error' | 'warning'
  text: string
  issue?: InferenceModelIssue
}

function modelIssues(model: InferenceModelMetrics): InferenceModelIssue[] {
  if (model.performance_issues && model.performance_issues.length) {
    return model.performance_issues
  }
  if (model.performance_issue) return [model.performance_issue]
  return []
}

function performanceLines(model: InferenceModelMetrics): PerformanceLine[] {
  const current = modelIssues(model).filter((issue) => issue.ongoing)
  const lines: PerformanceLine[] = current.map((issue) => ({
    severity: issueSeverity(issue.kind),
    text: formatIssue(issue),
    issue,
  }))
  const scrape = scrapeFailureSummary(model.pods || [])
  if (scrape) {
    const line: PerformanceLine = {
      severity: 'warning',
      text: `Warning — ${scrape}`,
    }
    const insertAt = lines.findIndex((item) => item.severity !== 'error')
    if (insertAt === -1) lines.push(line)
    else lines.splice(insertAt, 0, line)
  }
  return lines
}

function worstSeverity(lines: PerformanceLine[]): 'error' | 'warning' | null {
  if (!lines.length) return null
  return lines.some((line) => line.severity === 'error') ? 'error' : 'warning'
}

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

function toDatetimeLocal(ms: number): string {
  const date = new Date(ms)
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

function fromDatetimeLocal(value: string): number {
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : NaN
}

function summaryHoursForRange(
  rangeId: string,
  customFrom: string,
  customTo: string,
): number {
  if (rangeId === 'now') return NOW_GRAPH_HOURS
  if (rangeId === 'custom') {
    const start = fromDatetimeLocal(customFrom)
    const end = fromDatetimeLocal(customTo)
    if (!Number.isFinite(start) || !Number.isFinite(end)) return NOW_GRAPH_HOURS
    const spanHours = Math.abs(end - start) / (60 * 60 * 1000)
    return Math.min(168, Math.max(1, Math.ceil(spanHours || 1)))
  }
  const chip = LOOKBACK_CHIPS.find((item) => item.id === rangeId)
  const hours = chip?.hours
  if (hours == null || hours <= 0) return NOW_GRAPH_HOURS
  return Math.min(168, Math.max(1, hours))
}

function summaryLabelForRange(rangeId: string, hours: number): string {
  if (rangeId === 'now') return '6h'
  const chip = LOOKBACK_CHIPS.find((item) => item.id === rangeId)
  if (chip?.hours != null) return chip.label
  return `${hours}h`
}

function LookbackControls({
  rangeId,
  onRangeId,
  customFrom,
  customTo,
  onCustomFrom,
  onCustomTo,
}: {
  rangeId: string
  onRangeId: (id: string) => void
  customFrom: string
  customTo: string
  onCustomFrom: (value: string) => void
  onCustomTo: (value: string) => void
}) {
  return (
    <>
      <div className="inference-lookback" role="group" aria-label="Look back">
        {LOOKBACK_CHIPS.map((range) => (
          <button
            key={range.id}
            type="button"
            className={
              range.id === rangeId
                ? 'inference-lookback-chip is-active'
                : 'inference-lookback-chip'
            }
            onClick={() => {
              if (range.id === 'custom') {
                onCustomFrom(toDatetimeLocal(Date.now() - 60 * 60 * 1000))
                onCustomTo(toDatetimeLocal(Date.now()))
              }
              onRangeId(range.id)
            }}
          >
            {range.label}
          </button>
        ))}
      </div>
      {rangeId === 'custom' ? (
        <div className="inference-lookback-custom">
          <label>
            <span>From</span>
            <input
              type="datetime-local"
              value={customFrom}
              aria-label="Custom from"
              onChange={(event) => onCustomFrom(event.target.value)}
            />
          </label>
          <label>
            <span>To</span>
            <input
              type="datetime-local"
              value={customTo}
              aria-label="Custom to"
              onChange={(event) => onCustomTo(event.target.value)}
            />
          </label>
        </div>
      ) : null}
    </>
  )
}

function replicaCount(model: InferenceModelMetrics): string {
  return `${model.replicas_ready}/${model.replicas_desired}`
}

function extraHealthDetail(model: InferenceModelMetrics): string | null {
  const detail = model.health_detail?.trim()
  if (!detail) return null
  if (/^\d+\s*\/\s*\d+\s+ready$/i.test(detail)) return null
  return detail
}

type MetricChartPoint = {
  ts: number
  value: number | null
}

function chartPointsFromHistory(
  history: InferenceMetricPoint[],
  pick: (point: InferenceMetricPoint) => number | null | undefined,
): MetricChartPoint[] {
  return history
    .map((point) => {
      const ts = Date.parse(point.sampled_at)
      const value = pick(point)
      if (!Number.isFinite(ts)) return null
      return {
        ts,
        value: value != null && Number.isFinite(value) ? value : null,
      }
    })
    .filter((point): point is MetricChartPoint => point != null)
}

function peakInSeries(points: MetricChartPoint[]): MetricChartPoint | null {
  let best: MetricChartPoint | null = null
  for (const point of points) {
    if (point.value == null) continue
    if (best?.value == null || point.value > best.value) best = point
  }
  return best
}

function minInSeries(points: MetricChartPoint[]): MetricChartPoint | null {
  let best: MetricChartPoint | null = null
  for (const point of points) {
    if (point.value == null) continue
    if (best?.value == null || point.value < best.value) best = point
  }
  return best
}

function maxInSeries(points: MetricChartPoint[]): MetricChartPoint | null {
  return peakInSeries(points)
}

function avgInSeries(points: MetricChartPoint[]): number | null {
  const numeric = points
    .map((point) => point.value)
    .filter((value): value is number => value != null && Number.isFinite(value))
  if (!numeric.length) return null
  return numeric.reduce((sum, value) => sum + value, 0) / numeric.length
}

function lastInSeries(points: MetricChartPoint[]): MetricChartPoint | null {
  for (let index = points.length - 1; index >= 0; index -= 1) {
    const point = points[index]
    if (point.value != null) return point
  }
  return null
}

function formatChartTime(ts: number): string {
  return new Date(ts).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatChartTimeShort(ts: number): string {
  return new Date(ts).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  })
}

function windowActivitySummary(
  history: InferenceMetricPoint[],
  embed: boolean,
): string | null {
  if (!history.length) return null
  const tpsPoints = chartPointsFromHistory(history, (point) =>
    pointTps(point, embed),
  )
  const withTraffic = tpsPoints.filter((point) => (point.value ?? 0) > 0.5)
  if (!withTraffic.length) {
    return `${history.length} samples in this window · no traffic recorded yet`
  }
  const peak = peakInSeries(tpsPoints)
  const lastTraffic = [...withTraffic].reverse()[0]
  const peakLabel = peak
    ? `peak ${formatTps(peak.value)} at ${formatChartTime(peak.ts)}`
    : null
  const lastLabel = lastTraffic
    ? `last activity ${formatChartTime(lastTraffic.ts)}`
    : null
  return [
    `${history.length} samples · ${withTraffic.length} with traffic`,
    peakLabel,
    lastLabel,
  ]
    .filter(Boolean)
    .join(' · ')
}

function throughputStatCopy(
  points: MetricChartPoint[],
  liveValue: number | null,
  isNow: boolean,
  format: (value: number) => string,
): { primary: string; note: string | null } {
  const peak = peakInSeries(points)
  const last = lastInSeries(points)
  const avg = avgInSeries(points)
  if (isNow) {
    const primary = formatTps(liveValue)
    if (
      peak?.value != null &&
      (liveValue == null || peak.value > liveValue + 0.05)
    ) {
      return {
        primary,
        note: `Peak ${format(peak.value)} in window at ${formatChartTime(peak.ts)}`,
      }
    }
    return { primary, note: null }
  }
  if (peak?.value != null) {
    const parts = [
      avg != null ? `avg ${format(avg)}` : null,
      last?.value != null ? `last ${format(last.value)}` : null,
    ].filter(Boolean)
    return {
      primary: format(peak.value),
      note: parts.length
        ? `${parts.join(' · ')} · peak at ${formatChartTime(peak.ts)}`
        : `Peak at ${formatChartTime(peak.ts)}`,
    }
  }
  return {
    primary: formatTps(last?.value ?? liveValue),
    note: last ? `Last sample ${formatChartTime(last.ts)}` : null,
  }
}

function successStatCopy(
  points: MetricChartPoint[],
  liveValue: number | null | undefined,
  isNow: boolean,
): { primary: string; note: string | null } {
  const pctPoints = points.filter((point) => point.value != null)
  if (!pctPoints.length) {
    return { primary: formatSuccessRate(liveValue), note: null }
  }
  const min = minInSeries(pctPoints)
  const max = maxInSeries(pctPoints)
  if (isNow) {
    return {
      primary: formatSuccessRate(liveValue),
      note:
        min?.value != null &&
        liveValue != null &&
        min.value + 0.05 < liveValue * 100
          ? `Lowest ${min.value.toFixed(1)}% in window at ${formatChartTime(min.ts)}`
          : null,
    }
  }
  if (min?.value != null) {
    return {
      primary: `${min.value.toFixed(1)}%`,
      note:
        max?.value != null && max.value !== min.value
          ? `Lowest in window · best ${max.value.toFixed(1)}%`
          : 'Lowest success in window',
    }
  }
  return { primary: '—', note: null }
}

function latencyStatCopy(
  history: InferenceMetricPoint[],
  model: InferenceModelMetrics,
  isNow: boolean,
): { primary: ReactNode; note: string | null } {
  if (isNow) {
    const peak = maxInSeries(
      chartPointsFromHistory(history, (point) => point.ttft_p95_ms),
    )
    return {
      primary: (
        <>
          {formatLatency(model)}
          {formatLatencyWindow(model) ? (
            <span className="inference-monitor-stat-sub">
              {formatLatencyWindow(model)}
            </span>
          ) : null}
        </>
      ),
      note:
        peak?.value != null
          ? `Worst TTFT in window ${formatDurationMs(peak.value)} at ${formatChartTime(peak.ts)}`
          : null,
    }
  }
  const peak = maxInSeries(
    chartPointsFromHistory(history, (point) => point.ttft_p95_ms),
  )
  if (peak?.value != null) {
    return {
      primary: `TTFT ${formatDurationMs(peak.value)}`,
      note: `Worst in window at ${formatChartTime(peak.ts)}`,
    }
  }
  return { primary: '—', note: 'No latency samples in this window' }
}

const CHART_WIDTH = 320
const CHART_HEIGHT = 64
const CHART_PAD_X = 4
const CHART_PAD_Y = 8

function HistoryChart({
  label,
  points,
  format,
  highlight = 'peak',
}: {
  label: string
  points: MetricChartPoint[]
  format: (value: number) => string
  highlight?: 'peak' | 'last'
}) {
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null)
  const plotted = points.filter(
    (point): point is MetricChartPoint & { value: number } =>
      point.value != null && Number.isFinite(point.value),
  )
  if (plotted.length < 2) return null

  const values = plotted.map((point) => point.value)
  const rawMin = Math.min(...values)
  const rawMax = Math.max(...values)
  // Anchor at zero so a spike reads as a spike instead of filling the whole box.
  const min = rawMin > 0 ? 0 : rawMin
  const max = rawMax <= min ? min + 1 : rawMax
  const span = max - min

  const xFor = (index: number) =>
    CHART_PAD_X +
    (index / Math.max(plotted.length - 1, 1)) * (CHART_WIDTH - CHART_PAD_X * 2)
  const yFor = (value: number) =>
    CHART_PAD_Y +
    (1 - (value - min) / span) * (CHART_HEIGHT - CHART_PAD_Y * 2)

  const highlightPoint =
    highlight === 'last' ? lastInSeries(plotted) : peakInSeries(plotted)
  const highlightIndex = highlightPoint
    ? plotted.findIndex((point) => point.ts === highlightPoint.ts)
    : -1

  const activeIndex =
    hoveredIndex != null && hoveredIndex >= 0 && hoveredIndex < plotted.length
      ? hoveredIndex
      : null
  const active = activeIndex != null ? plotted[activeIndex] : null
  const readout = active ?? highlightPoint ?? plotted[plotted.length - 1]

  const handleMove = (event: ReactMouseEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const ratio = (event.clientX - rect.left) / rect.width
    const usable =
      (ratio * CHART_WIDTH - CHART_PAD_X) / (CHART_WIDTH - CHART_PAD_X * 2)
    const index = Math.round(usable * (plotted.length - 1))
    setHoveredIndex(Math.min(Math.max(index, 0), plotted.length - 1))
  }

  const linePoints = plotted
    .map((point, index) => `${xFor(index).toFixed(1)},${yFor(point.value).toFixed(1)}`)
    .join(' ')
  const areaPoints = `${xFor(0).toFixed(1)},${(CHART_HEIGHT - CHART_PAD_Y).toFixed(1)} ${linePoints} ${xFor(plotted.length - 1).toFixed(1)},${(CHART_HEIGHT - CHART_PAD_Y).toFixed(1)}`

  const tooltipLeft = activeIndex != null
    ? (xFor(activeIndex) / CHART_WIDTH) * 100
    : null

  return (
    <div className="inference-history-chart">
      <div className="inference-history-chart-scale" aria-hidden="true">
        <span>{format(max)}</span>
        <span>{format(min)}</span>
      </div>
      <div className="inference-history-chart-plot">
        <svg
          viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
          preserveAspectRatio="none"
          className="inference-spark-svg inference-history-chart-svg"
          role="img"
          aria-label={`${label} ${readout?.value != null ? format(readout.value) : 'history'}`}
          onMouseMove={handleMove}
          onMouseLeave={() => setHoveredIndex(null)}
        >
          <polygon
            className="inference-history-chart-area"
            points={areaPoints}
          />
          <line
            x1={CHART_PAD_X}
            x2={CHART_WIDTH - CHART_PAD_X}
            y1={CHART_HEIGHT - CHART_PAD_Y}
            y2={CHART_HEIGHT - CHART_PAD_Y}
            className="inference-history-chart-floor"
            vectorEffect="non-scaling-stroke"
          />
          <polyline
            fill="none"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
            points={linePoints}
          />
          {highlightIndex >= 0 && (
            <circle
              cx={xFor(highlightIndex)}
              cy={yFor(plotted[highlightIndex].value)}
              r={3.5}
              className="inference-history-chart-point is-peak"
            />
          )}
          {activeIndex != null && (
            <g className="inference-history-chart-cursor">
              <line
                x1={xFor(activeIndex)}
                x2={xFor(activeIndex)}
                y1={CHART_PAD_Y}
                y2={CHART_HEIGHT - CHART_PAD_Y}
                vectorEffect="non-scaling-stroke"
              />
              <circle
                cx={xFor(activeIndex)}
                cy={yFor(plotted[activeIndex].value)}
                r={4}
                className="inference-history-chart-point is-active"
              />
            </g>
          )}
        </svg>
        {active && tooltipLeft != null && (
          <div
            className="inference-history-chart-tip"
            style={{ left: `${tooltipLeft}%` }}
          >
            <strong>{format(active.value)}</strong>
            <span>{formatChartTime(active.ts)}</span>
          </div>
        )}
      </div>
      <div className="inference-history-chart-axis">
        <span>{formatChartTimeShort(plotted[0].ts)}</span>
        <span>
          {highlightPoint?.value != null
            ? `${highlight === 'last' ? 'Last' : 'Highest'}: ${format(highlightPoint.value)} at ${formatChartTimeShort(highlightPoint.ts)}`
            : 'Move your mouse over the chart'}
        </span>
        <span>{formatChartTimeShort(plotted[plotted.length - 1].ts)}</span>
      </div>
    </div>
  )
}

function TrafficSampleLog({
  history,
  embed,
}: {
  history: InferenceMetricPoint[]
  embed: boolean
}) {
  const rows = [...history]
    .reverse()
    .filter((point) => {
      const tps = pointTps(point, embed)
      return (
        (tps != null && tps > 0) ||
        point.success_rate != null ||
        point.ttft_p95_ms != null ||
        (point.requests_waiting ?? 0) > 0
      )
    })
    .slice(0, 12)
    .reverse()
  if (rows.length < 2) return null
  return (
    <details className="inference-monitor-samples">
      <summary>Activity log ({rows.length} samples with traffic)</summary>
      <table className="inference-monitor-samples-table">
        <thead>
          <tr>
            <th scope="col">Time</th>
            <th scope="col">Token/s</th>
            <th scope="col">Prompt/s</th>
            <th scope="col">Success</th>
            <th scope="col">Queue</th>
            <th scope="col">TTFT</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((point) => (
            <tr key={point.sampled_at}>
              <td>{formatChartTime(Date.parse(point.sampled_at))}</td>
              <td>{formatTps(point.generation_tps)}</td>
              <td>{formatTps(point.prompt_tps)}</td>
              <td>{formatSuccessRate(point.success_rate)}</td>
              <td>{formatQueue(null, point.requests_waiting)}</td>
              <td>
                {point.ttft_p95_ms != null
                  ? formatDurationMs(point.ttft_p95_ms)
                  : '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

type MetricBand = 'ok' | 'warn' | 'danger' | 'idle'

type MetricGuide = {
  good: string
  watch: string
  bad: string
  idle?: string
  action: string
}

// Mirrors the backend defaults in inference_monitoring_service.py. Admins can
// change them under Alert rules; the guide text says "default" for that reason.
const DEFAULT_THRESHOLDS = {
  ttftMs: 1000,
  tps: 10,
  queue: 8,
  successPct: 95,
  kvPct: 95,
}

function bandAbove(
  value: number | null | undefined,
  threshold: number,
): MetricBand | undefined {
  if (value == null || !Number.isFinite(value)) return undefined
  if (value >= threshold) return 'danger'
  if (threshold > 0 && value >= threshold * 0.8) return 'warn'
  return 'ok'
}

function bandBelow(
  value: number | null | undefined,
  threshold: number,
): MetricBand | undefined {
  if (value == null || !Number.isFinite(value)) return undefined
  if (value < threshold) return 'danger'
  if (threshold > 0 && value < threshold * 1.1) return 'warn'
  return 'ok'
}

function toBand(status: string | null | undefined): MetricBand | undefined {
  if (status === 'ok' || status === 'warn' || status === 'danger') return status
  return undefined
}

const BAND_LABEL: Record<MetricBand, string> = {
  ok: 'Good',
  warn: 'Watch',
  danger: 'Needs attention',
  idle: 'Idle',
}

const GUIDES: Record<string, MetricGuide> = {
  ttft: {
    good: `Under ${(DEFAULT_THRESHOLDS.ttftMs * 0.8) / 1000} s — the first word shows up almost instantly.`,
    watch: `Between ${(DEFAULT_THRESHOLDS.ttftMs * 0.8) / 1000} s and ${DEFAULT_THRESHOLDS.ttftMs / 1000} s — starting to feel slow, usually because the model is busy.`,
    bad: `Over ${DEFAULT_THRESHOLDS.ttftMs / 1000} s — users are waiting for the first word. The model is overloaded or sharing the GPU.`,
    action:
      'Check Waiting in line and Memory for conversations. If both are high, add a replica or move to a bigger GPU.',
  },
  success: {
    good: 'Every request got a full answer.',
    watch: `Just above ${DEFAULT_THRESHOLDS.successPct}% — a few requests failed or were cancelled.`,
    bad: `Under ${DEFAULT_THRESHOLDS.successPct}% — requests are failing.`,
    action:
      'Open Logs on the Models page. Common causes: prompts longer than the context limit, clients timing out, pod restarts.',
  },
  queue: {
    good: 'Nobody is waiting — every request starts right away.',
    watch: `Up to ${Math.round(DEFAULT_THRESHOLDS.queue * 0.8)} waiting — the model is near its limit.`,
    bad: `${DEFAULT_THRESHOLDS.queue} or more waiting — users are queued and everyone gets slower.`,
    action:
      'Reduce concurrent users, raise --max-num-seqs in Advanced, or add another replica / GPU.',
  },
  tps: {
    good: 'Answers stream out at a comfortable reading pace.',
    watch: `Around ${DEFAULT_THRESHOLDS.tps} tokens/s during traffic — slower than most people read.`,
    bad: `Under ${DEFAULT_THRESHOLDS.tps} tokens/s while requests are running — answers crawl out word by word.`,
    idle: 'Nobody is asking right now. 0 here is normal when the line is empty.',
    action:
      'Usually the model is too big for the card or running on CPU. Check GPU memory and the deployment profile.',
  },
  prompt: {
    good: 'Prompts are read quickly.',
    watch: `Around ${DEFAULT_THRESHOLDS.tps} tokens/s — long prompts will feel slow to start.`,
    bad: `Under ${DEFAULT_THRESHOLDS.tps} tokens/s — even short prompts take a while before the model starts answering.`,
    idle: 'Nobody is asking right now. 0 here is normal when the line is empty.',
    action:
      'Same fixes as Token/Sec: a smaller model, a bigger GPU, or fewer concurrent users.',
  },
  kv: {
    good: `Under ${Math.round(DEFAULT_THRESHOLDS.kvPct * 0.8)}% — plenty of room for new conversations.`,
    watch: `${Math.round(DEFAULT_THRESHOLDS.kvPct * 0.8)}–${DEFAULT_THRESHOLDS.kvPct}% — getting full; long conversations will soon have to wait.`,
    bad: `${DEFAULT_THRESHOLDS.kvPct}% or more — full. New requests wait until an old one finishes.`,
    action:
      'Lower --max-model-len, cap concurrent requests, or raise --gpu-memory-utilization if the card has free memory.',
  },
}

function guideLine(guide: MetricGuide, band: MetricBand | undefined): string | null {
  if (band === 'ok') return guide.good
  if (band === 'warn') return guide.watch
  if (band === 'danger') return guide.bad
  if (band === 'idle') return guide.idle ?? null
  return null
}

function StatusBadge({ band }: { band: MetricBand | undefined }) {
  if (!band) return null
  return (
    <span className={`inference-stat-badge is-${band}`}>{BAND_LABEL[band]}</span>
  )
}

function Stat({
  label,
  value,
  sub,
  wide,
  chartPoints,
  format,
  hint,
  status,
  guide,
  valueNote,
  chartHighlight = 'peak',
}: {
  label: string
  value: ReactNode
  sub?: ReactNode
  wide?: boolean
  chartPoints?: MetricChartPoint[]
  format?: (value: number) => string
  hint?: string
  status?: MetricBand
  guide?: MetricGuide
  valueNote?: ReactNode
  chartHighlight?: 'peak' | 'last'
}) {
  const statusClass =
    status === 'danger' ? ' is-danger' : status === 'warn' ? ' is-warn' : ''
  const why = guide ? guideLine(guide, status) : null
  return (
    <div
      className={
        (wide
          ? 'inference-monitor-stat inference-monitor-stat-wide'
          : 'inference-monitor-stat') + statusClass
      }
    >
      <dt>
        <span className="inference-monitor-stat-label">
          {label}
          {hint ? <InfoTooltip text={hint} always /> : null}
        </span>
        <StatusBadge band={status} />
      </dt>
      <dd>
        {value}
        {sub}
        {valueNote ? (
          <span className="inference-monitor-stat-sub">{valueNote}</span>
        ) : null}
      </dd>
      {why ? <p className="inference-monitor-stat-why">{why}</p> : null}
      {chartPoints && format ? (
        <HistoryChart
          label={label}
          points={chartPoints}
          format={format}
          highlight={chartHighlight}
        />
      ) : null}
      {guide ? (
        <details className="inference-monitor-guide">
          <summary>When to pay attention</summary>
          <ul>
            <li>
              <span className="inference-stat-badge is-ok">Good</span>
              {guide.good}
            </li>
            <li>
              <span className="inference-stat-badge is-warn">Watch</span>
              {guide.watch}
            </li>
            <li>
              <span className="inference-stat-badge is-danger">
                Needs attention
              </span>
              {guide.bad}
            </li>
            <li className="inference-monitor-guide-action">
              <strong>What to do:</strong> {guide.action}
            </li>
          </ul>
        </details>
      ) : null}
    </div>
  )
}

function pointTps(point: InferenceMetricPoint, embed: boolean): number | null {
  const value = embed
    ? point.prompt_tps
    : (point.generation_tps ?? point.prompt_tps)
  return value != null && Number.isFinite(value) ? value : null
}

function formatQueue(
  running: number | null | undefined,
  waiting: number | null | undefined,
): string {
  if (running == null && waiting == null) return '—'
  if (running == null) return `${waiting} waiting`
  if (waiting == null) return `${running} running`
  return `${running} running / ${waiting} waiting`
}

function formatSuccessRate(value: number | null | undefined): string {
  if (value != null && Number.isFinite(value)) {
    return `${(value * 100).toFixed(1)}%`
  }
  return '—'
}

function issueOverlapsWindow(
  issue: InferenceModelIssue,
  fromMs: number,
  toMs: number,
): boolean {
  const start = Date.parse(issue.started_at)
  if (!Number.isFinite(start)) return false
  const rawEnd =
    issue.ongoing || !issue.ended_at ? Date.now() : Date.parse(issue.ended_at)
  const end = Number.isFinite(rawEnd) ? rawEnd : Date.now()
  return start <= toMs && end >= fromMs
}

function ruleUnitLabel(unit: string): string {
  if (unit === 'ms') return 'ms'
  if (unit === 'tok/s') return 'tok/s'
  if (unit === 'percent') return '%'
  if (unit === 'requests') return 'waiting'
  return unit
}

function ruleThresholdStep(unit: string): string {
  if (unit === 'tok/s') return '0.1'
  if (unit === 'percent') return '0.1'
  return '1'
}

function AlertRulesWindow({
  models,
  onClose,
}: {
  models: Array<{ namespace: string; name: string }>
  onClose: () => void
}) {
  const [rules, setRules] = useState<InferenceMonitoringRule[] | null>(null)
  const [email, setEmail] = useState('')
  const [smtpConfigured, setSmtpConfigured] = useState(false)
  const [picks, setPicks] = useState<Record<string, string[]>>({})
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    getInferenceMonitoringRules()
      .then((data) => {
        if (cancelled) return
        const loaded = data.rules || []
        setRules(loaded)
        setEmail(data.email || '')
        setSmtpConfigured(!!data.smtp_configured)
        const next: Record<string, string[]> = {}
        const saved = data.subscriptions || []
        for (const item of saved) {
          next[modelSubKey(item.namespace, item.name)] = [...item.rule_keys]
        }
        setPicks(next)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(getErrorMessage(err, 'Failed to load alert rules'))
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  const updateRule = (
    key: string,
    patch: Partial<Pick<InferenceMonitoringRule, 'enabled' | 'threshold'>>,
  ) => {
    setRules((current) =>
      (current || []).map((rule) =>
        rule.key === key ? { ...rule, ...patch } : rule,
      ),
    )
  }

  const defaultsFor = (currentRules: InferenceMonitoringRule[]) =>
    currentRules.filter((rule) => rule.enabled).map((rule) => rule.key)

  const keysFor = (
    modelKey: string,
    currentRules: InferenceMonitoringRule[],
  ) =>
    Object.prototype.hasOwnProperty.call(picks, modelKey)
      ? picks[modelKey]
      : defaultsFor(currentRules)

  const togglePick = (modelKey: string, ruleKey: string, on: boolean) => {
    setPicks((current) => {
      const base = Object.prototype.hasOwnProperty.call(current, modelKey)
        ? current[modelKey]
        : defaultsFor(rules || [])
      const have = new Set(base)
      if (on) have.add(ruleKey)
      else have.delete(ruleKey)
      return { ...current, [modelKey]: Array.from(have) }
    })
  }

  const listedModels = (() => {
    const seen = new Set<string>()
    const out: Array<{ namespace: string; name: string }> = []
    for (const model of models) {
      const key = modelSubKey(model.namespace, model.name)
      if (seen.has(key)) continue
      seen.add(key)
      out.push(model)
    }
    for (const key of Object.keys(picks)) {
      if (seen.has(key) || !key.includes('/')) continue
      const slash = key.indexOf('/')
      seen.add(key)
      out.push({ namespace: key.slice(0, slash), name: key.slice(slash + 1) })
    }
    return out
  })()

  const handleSave = async () => {
    if (!rules) return
    setSaving(true)
    setError(null)
    try {
      const subscriptions: InferenceMonitoringSubscription[] = listedModels.map(
        (model) => ({
          namespace: model.namespace,
          name: model.name,
          rule_keys: keysFor(modelSubKey(model.namespace, model.name), rules),
        }),
      )
      const saved = await updateInferenceMonitoringRules({
        rules: rules.map((rule) => ({
          key: rule.key,
          enabled: rule.enabled,
          threshold: rule.threshold,
        })),
        email,
        subscriptions,
      })
      setRules(saved.rules || [])
      setEmail(saved.email || '')
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to save alert rules'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="inference-rules-overlay"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="inference-rules-dialog"
        role="dialog"
        aria-labelledby="inference-rules-title"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-header">
          <h2 id="inference-rules-title">Alert rules</h2>
          <button type="button" className="modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-body">
          <p className="inference-rules-lead">
            Pick the serving models to watch, which bottlenecks apply to each,
            and the email that should receive a message when one of those issues
            starts. Thresholds are shared. Pod crashes and out-of-memory still
            show on the card for every model.
          </p>
          <label className="inference-rules-email">
            <span>Send mail to</span>
            <input
              type="text"
              value={email}
              placeholder="ops@example.com"
              aria-label="Alert email"
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <p className="inference-rules-smtp">
            {smtpConfigured
              ? 'Mail is sent when an issue starts on a model you picked.'
              : 'Mail is saved here, but the platform has no SMTP host yet (set SMTP_HOST). Issues still show on the card.'}
          </p>
          {rules ? (
            <>
              <h3 className="inference-rules-section">Thresholds</h3>
              <div className="inference-rules-list">
                {rules.map((rule) => (
                  <div key={rule.key} className="inference-rules-row">
                    <div className="inference-rules-copy">
                      <strong>{rule.label}</strong>
                      <p>
                        {rule.description} Warn when {rule.comparison} this
                        threshold.
                      </p>
                    </div>
                    <div className="inference-rules-threshold">
                      <input
                        type="number"
                        min={rule.min_threshold}
                        max={rule.max_threshold}
                        step={ruleThresholdStep(rule.unit)}
                        value={rule.threshold}
                        aria-label={`${rule.label} threshold`}
                        onChange={(event) =>
                          updateRule(rule.key, {
                            threshold: Number(event.target.value),
                          })
                        }
                      />
                      <span>{ruleUnitLabel(rule.unit)}</span>
                    </div>
                  </div>
                ))}
              </div>
              <h3 className="inference-rules-section">Models</h3>
              {listedModels.length ? (
                <div className="inference-rules-models">
                  {listedModels.map((model) => {
                    const key = modelSubKey(model.namespace, model.name)
                    const selected = new Set(keysFor(key, rules))
                    return (
                      <fieldset key={key} className="inference-rules-model">
                        <legend>
                          {model.name}
                          {model.namespace ? (
                            <span> · {model.namespace}</span>
                          ) : null}
                        </legend>
                        <div className="inference-rules-model-keys">
                          {rules.map((rule) => (
                            <label key={rule.key}>
                              <input
                                type="checkbox"
                                checked={selected.has(rule.key)}
                                onChange={(event) =>
                                  togglePick(
                                    key,
                                    rule.key,
                                    event.target.checked,
                                  )
                                }
                              />
                              {rule.label}
                            </label>
                          ))}
                        </div>
                      </fieldset>
                    )
                  })}
                </div>
              ) : (
                <p className="inference-rules-lead">
                  No serving models on the dashboard yet. You can still save the
                  mail address and thresholds.
                </p>
              )}
            </>
          ) : error ? null : (
            <p className="inference-rules-lead">Loading rules…</p>
          )}
          {error ? <p className="inference-rules-error">{error}</p> : null}
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleSave()}
            disabled={saving || !rules}
          >
            {saving ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  )
}

function ModelCard({
  model,
  rangeId,
  customFrom,
  customTo,
  isAdmin,
  acknowledgingId,
  onAcknowledge,
}: {
  model: InferenceModelMetrics
  rangeId: string
  customFrom: string
  customTo: string
  isAdmin: boolean
  acknowledgingId: number | null
  onAcknowledge: (issue: InferenceModelIssue) => void
}) {

  const allHistory = model.history || []
  const isNow = rangeId === 'now'
  const chip = LOOKBACK_CHIPS.find((item) => item.id === rangeId)
  const customStart = fromDatetimeLocal(customFrom)
  const customEnd = fromDatetimeLocal(customTo)
  const windowStart = isNow
    ? Date.now() - NOW_GRAPH_HOURS * 60 * 60 * 1000
    : rangeId === 'custom'
      ? Math.min(customStart, customEnd)
      : Date.now() - (chip?.hours || 0) * 60 * 60 * 1000
  const windowEnd =
    rangeId === 'custom' ? Math.max(customStart, customEnd) : Date.now()
  const history = allHistory.filter((point) => {
    const ts = Date.parse(point.sampled_at)
    return (
      Number.isFinite(ts) &&
      Number.isFinite(windowStart) &&
      Number.isFinite(windowEnd) &&
      ts >= windowStart &&
      ts <= windowEnd
    )
  })
  const embed = model.runtime === 'vllm_embed'
  const runtimeLabel = RUNTIME_LABEL[model.runtime] || model.runtime
  const primaryLabel = model.runtime === 'whisper' ? 'Throughput' : 'Token/Sec'
  const healthExtra = extraHealthDetail(model)

  const liveLines = performanceLines(model)
  const windowIssues = modelIssues(model).filter((issue) =>
    issueOverlapsWindow(issue, windowStart, windowEnd),
  )
  const lines = isNow
    ? liveLines
    : windowIssues.map((issue) => ({
        severity: issueSeverity(issue.kind),
        text: formatIssue(issue),
        issue,
      }))
  const severity = worstSeverity(lines)
  const performanceEmpty = isNow
    ? 'No recent issues'
    : 'No issues in this period'

  const tpsChartPoints = chartPointsFromHistory(history, (point) =>
    pointTps(point, embed),
  )
  const promptChartPoints = chartPointsFromHistory(
    history,
    (point) => point.prompt_tps,
  )
  const queueChartPoints = chartPointsFromHistory(
    history,
    (point) => point.requests_waiting,
  )
  const ttftChartPoints = chartPointsFromHistory(
    history,
    (point) => point.ttft_p95_ms,
  )
  const successChartPoints = chartPointsFromHistory(history, (point) =>
    point.success_rate != null ? point.success_rate * 100 : null,
  )
  const kvChartPoints = chartPointsFromHistory(
    history,
    (point) => point.gpu_cache_usage_pct,
  )
  const vramChartPoints = chartPointsFromHistory(
    history,
    (point) => point.gpu_memory_used_mib,
  )
  const activitySummary = windowActivitySummary(history, embed)
  const tokenStat = throughputStatCopy(
    tpsChartPoints,
    isNow
      ? embed
        ? model.prompt_tps ?? null
        : model.generation_tps ?? null
      : null,
    isNow,
    formatTps,
  )
  const promptStat = throughputStatCopy(
    promptChartPoints,
    model.prompt_tps ?? null,
    isNow,
    formatTps,
  )
  const successStat = successStatCopy(
    successChartPoints,
    model.success_rate,
    isNow,
  )
  const latencyStat = latencyStatCopy(history, model, isNow)
  const queuePeak = maxInSeries(queueChartPoints)
  const kvPeak = maxInSeries(kvChartPoints)
  const ttftPeak = maxInSeries(ttftChartPoints)
  const successMin = minInSeries(successChartPoints)
  const tpsPeak = peakInSeries(tpsChartPoints)
  const promptPeak = peakInSeries(promptChartPoints)

  // Live view trusts the backend band (it applies the admin's thresholds).
  // Look-back views judge the worst moment in the window with the defaults.
  const ttftBand = isNow
    ? toBand(model.metric_status?.ttft_p95_ms)
    : bandAbove(ttftPeak?.value, DEFAULT_THRESHOLDS.ttftMs)
  const successBand = isNow
    ? toBand(model.metric_status?.success_rate)
    : bandBelow(successMin?.value, DEFAULT_THRESHOLDS.successPct)
  const queueBand = isNow
    ? toBand(model.metric_status?.requests_waiting)
    : bandAbove(queuePeak?.value, DEFAULT_THRESHOLDS.queue)
  const kvBand = isNow
    ? toBand(model.metric_status?.gpu_cache_usage_pct)
    : bandAbove(kvPeak?.value, DEFAULT_THRESHOLDS.kvPct)
  const liveTps = embed ? model.prompt_tps : model.generation_tps
  const tpsIdle = isNow
    ? (model.requests_running ?? 0) === 0 && (liveTps ?? 0) < 0.5
    : (tpsPeak?.value ?? 0) < 0.5
  const tpsBand: MetricBand | undefined = tpsIdle
    ? 'idle'
    : isNow
      ? toBand(model.metric_status?.generation_tps)
      : bandBelow(tpsPeak?.value, DEFAULT_THRESHOLDS.tps)
  const promptIdle = isNow
    ? (model.requests_running ?? 0) === 0 && (model.prompt_tps ?? 0) < 0.5
    : (promptPeak?.value ?? 0) < 0.5
  const promptBand: MetricBand | undefined = promptIdle
    ? 'idle'
    : isNow
      ? toBand(model.metric_status?.prompt_tps)
      : bandBelow(promptPeak?.value, DEFAULT_THRESHOLDS.tps)
  const queue = isNow
    ? formatQueue(model.requests_running, model.requests_waiting)
    : queuePeak?.value != null
      ? `up to ${queuePeak.value} waiting`
      : '0 waiting'
  const kv = isNow
    ? formatKvOccupancy(model)
    : kvPeak?.value != null
      ? `${kvPeak.value.toFixed(1)}%`
      : '—'
  const kvNote = isNow
    ? formatKvSize(model)
    : kvPeak?.value != null
      ? `Highest at ${formatChartTime(kvPeak.ts)}`
      : null
  const vramPeak = maxInSeries(vramChartPoints)
  const vramLive = formatVram(model)
  const gpuUnavailable =
    isGpuWorkload(model) &&
    !model.gpu &&
    model.gpu_memory_used_mib == null &&
    model.gpu_memory_total_mib == null
  const vram = isNow
    ? vramLive === '—'
      ? gpuUnavailable
        ? 'GPU metrics unavailable'
        : 'Not reported'
      : vramLive
    : vramPeak?.value != null
      ? `${formatMib(vramPeak.value)} MiB`
      : vramLive === '—'
        ? gpuUnavailable
          ? 'GPU metrics unavailable'
          : 'Not reported'
        : vramLive
  const vramNote =
    !isNow && vramPeak
      ? `Highest at ${formatChartTime(vramPeak.ts)}`
      : model.gpu?.sharing_mode === 'time-slicing'
        ? 'Physical card (may be shared)'
        : null
  const gpuIdentity = formatGpuIdentity(model)
  const gpuUtilLive = formatGpuUtil(model)
  const gpuUtil =
    gpuUnavailable
      ? 'GPU metrics unavailable'
      : isNow
        ? gpuUtilLive === '—'
          ? model.gpu
            ? 'Not reported'
            : isGpuWorkload(model)
              ? 'GPU metrics unavailable'
              : '—'
          : gpuUtilLive
        : '—'
  const timeSliced = model.gpu?.sharing_mode === 'time-slicing'
  const utilLabel = 'Physical GPU utilization'
  const utilHint = timeSliced
    ? 'Compute utilization of the physical GPU card. Multiple workloads may share this card via time-slicing, so this is not model-specific.'
    : 'Compute utilization of the physical GPU card (DCGM). Separate from KV-cache occupancy below.'

  return (
    <article className="inference-monitor-card" data-testid="monitor-card">
      <header className="inference-monitor-card-head">
        <div>
          <h2 className="inference-monitor-name">{model.name}</h2>
          <div className="inference-monitor-sub">
            {runtimeLabel}
            {model.namespace ? ` · ${model.namespace}` : ''}
            {timeSliced ? (
              <>
                {' · '}
                <span
                  className="inference-gallery-pill"
                  title="This card is time-sliced. Physical GPU utilization may include other workloads sharing the same GPU."
                >
                  Time-sliced
                </span>
              </>
            ) : null}
          </div>
        </div>
        <div className="inference-monitor-health">
          <div className="inference-monitor-health-row">
            <span
              className={healthClass(model.health)}
              title="Kubernetes pod readiness"
            >
              {healthLabel(model.health)}
            </span>
            <span className="inference-monitor-replicas">
              {replicaCount(model)}
            </span>
          </div>
          {healthExtra ? (
            <p className="inference-monitor-detail">{healthExtra}</p>
          ) : null}
          {model.restarts ? (
            <p className="inference-monitor-detail">
              {model.restarts} restart{model.restarts === 1 ? '' : 's'}
            </p>
          ) : null}
        </div>
      </header>
      {activitySummary ? (
        <p className="inference-monitor-window-summary">{activitySummary}</p>
      ) : null}
      {!isNow && !history.length ? (
        <p className="inference-lookback-when">No samples in this range yet.</p>
      ) : null}
      <dl className="inference-monitor-stats">
        <div
          className={
            severity
              ? `inference-monitor-stat inference-monitor-stat-wide inference-monitor-issue inference-monitor-issue-${severity}`
              : 'inference-monitor-stat inference-monitor-stat-wide'
          }
        >
          <dt>
            Problems
            <InfoTooltip
              always
              text="Crashes, out-of-memory, long queues, slow responses. Ongoing problems stay listed until they clear. Admins can acknowledge an issue so the team knows it was seen; acknowledging does not hide it."
            />
          </dt>
          <dd>
            {lines.length ? (
              <ul className="inference-monitor-issue-list">
                {lines.map((line, index) => {
                  const issue = line.issue
                  const showAck =
                    isAdmin &&
                    isNow &&
                    issue?.id != null &&
                    issue.ongoing &&
                    !issue.acknowledged_at
                  return (
                    <li key={`${issue?.id ?? line.text}-${index}`}>
                      <div>{line.text}</div>
                      {issue?.acknowledged_at ? (
                        <div className="inference-section-meta">
                          Acknowledged by {issue.acknowledged_by || 'admin'}
                          {issue.acknowledge_note
                            ? ` · ${issue.acknowledge_note}`
                            : ''}
                        </div>
                      ) : null}
                      {showAck ? (
                        <div className="inference-monitor-issue-actions">
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={acknowledgingId === issue.id}
                            onClick={() => onAcknowledge(issue)}
                          >
                            {acknowledgingId === issue.id
                              ? 'Acknowledging…'
                              : 'Acknowledge'}
                          </button>
                        </div>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            ) : (
              performanceEmpty
            )}
          </dd>
        </div>
        <Stat
          label="Response time"
          hint="How long a user waits before the first word appears. Under 1 second feels instant. Over 1 second, people notice. When looking back, this shows the slowest moment in the window."
          status={ttftBand}
          guide={GUIDES.ttft}
          value={latencyStat.primary}
          valueNote={latencyStat.note}
          wide
          chartPoints={ttftChartPoints}
          format={formatDurationMs}
        />
        <Stat
          label="Success"
          hint="Share of requests that finished with a full answer. 100% is healthy. Anything lower means some requests failed, timed out, or were cancelled. When looking back, this shows the lowest point in the window."
          status={successBand}
          guide={GUIDES.success}
          value={successStat.primary}
          valueNote={successStat.note}
          chartPoints={successChartPoints}
          format={(value) => `${value.toFixed(1)}%`}
        />
        <Stat
          label="Waiting in line"
          hint="Requests that arrived but have not started yet. 0 means the model keeps up. A growing number means it is overloaded and users are waiting. When looking back, this shows the longest line in the window."
          status={queueBand}
          guide={GUIDES.queue}
          value={queue}
          valueNote={
            !isNow && queuePeak && (queuePeak.value ?? 0) > 0
              ? `Longest line at ${formatChartTime(queuePeak.ts)}`
              : null
          }
          chartPoints={queueChartPoints}
          format={(value) => `${value}`}
        />
        <Stat
          label={primaryLabel}
          hint="How many words (tokens) the model writes per second. Higher is faster. 0 just means nobody is asking right now. When looking back, this shows the busiest moment in the window."
          status={tpsBand}
          guide={GUIDES.tps}
          value={tokenStat.primary}
          valueNote={tokenStat.note}
          chartPoints={model.runtime === 'whisper' ? undefined : tpsChartPoints}
          format={formatTps}
        />
        {model.runtime === 'vllm_generate' && (
          <Stat
            label="Reading speed"
            hint="How fast the model reads the prompt (input tokens per second). Long prompts push this up. When looking back, this shows the busiest moment in the window."
            status={promptBand}
            guide={GUIDES.prompt}
            value={promptStat.primary}
            valueNote={promptStat.note}
            chartPoints={promptChartPoints}
            format={formatTps}
          />
        )}
        <Stat
          label="Memory for conversations"
          hint="How much of the GPU memory reserved for active conversations (the KV cache) is in use. Low is fine. Near 100% means new requests start waiting in line. This is not the size of the model itself, and it is not physical GPU compute utilization."
          status={kvBand}
          guide={GUIDES.kv}
          value={kv}
          valueNote={kvNote}
          chartPoints={kvChartPoints}
          format={(value) => `${value.toFixed(1)}%`}
        />
        {(isGpuWorkload(model) || model.gpu) && (
          <Stat
            label="GPU"
            hint="Physical GPU assigned to this model (index and card name)."
            value={gpuIdentity || (gpuUnavailable ? 'GPU metrics unavailable' : '—')}
          />
        )}
        {(isGpuWorkload(model) || model.gpu) && (
          <Stat
            label={utilLabel}
            hint={utilHint}
            value={gpuUtil}
          />
        )}
        <Stat
          label="GPU VRAM"
          hint="Framebuffer used / total on the matched physical GPU (weights, KV cache, and engine overhead). Shown only when that GPU can be identified."
          value={vram}
          valueNote={vramNote}
          chartPoints={vramChartPoints}
          format={(value) => `${formatMib(value)} MiB`}
        />
      </dl>
      <TrafficSampleLog history={history} embed={embed} />
      {model.external_hostname && (
        <p className="inference-monitor-endpoint">{model.external_hostname}</p>
      )}
    </article>
  )
}

function HeadlineSpark({ values }: { values: number[] }) {
  if (!values.length) return null
  const max = Math.max(...values, 1)
  const pts = values
    .map((v, i) => {
      const x = values.length === 1 ? 0 : (i / (values.length - 1)) * 100
      const y = 26 - (v / max) * 24
      return `${x},${y}`
    })
    .join(' ')
  return (
    <svg
      className="inference-monitor-headline-spark"
      viewBox="0 0 100 28"
      aria-hidden
    >
      <polyline fill="none" stroke="currentColor" strokeWidth="1.5" points={pts} />
    </svg>
  )
}

const InferenceMonitoring = () => {
  const { isAdmin } = useAuth()
  const confirm = useConfirm()
  const [snapshot, setSnapshot] = useState<InferenceMonitoringSnapshot | null>(
    null,
  )
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [fatal, setFatal] = useState<'none' | 'no-cluster' | 'proxy'>('none')
  const [pollStopped, setPollStopped] = useState(false)
  const [rulesOpen, setRulesOpen] = useState(false)
  const [summary, setSummary] = useState<InferenceMonitoringSummary | null>(
    null,
  )
  const [hiddenModels, setHiddenModels] = useState<Set<string>>(() =>
    readHiddenModels(),
  )
  const [rangeId, setRangeId] = useState('now')
  const [customFrom, setCustomFrom] = useState(() =>
    toDatetimeLocal(Date.now() - 60 * 60 * 1000),
  )
  const [customTo, setCustomTo] = useState(() => toDatetimeLocal(Date.now()))
  const [modelQuery, setModelQuery] = useState('')
  const [acknowledgingId, setAcknowledgingId] = useState<number | null>(null)
  const [ackError, setAckError] = useState<string | null>(null)
  const failCount = useRef(0)
  const inFlight = useRef(false)
  const hasSnapshot = useRef(false)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const summaryHoursRef = useRef(NOW_GRAPH_HOURS)

  const summaryHours = summaryHoursForRange(rangeId, customFrom, customTo)
  summaryHoursRef.current = summaryHours
  const summaryWindowLabel = summaryLabelForRange(rangeId, summaryHours)

  const load = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    try {
      const data = await getInferenceMonitoring()
      setSnapshot(data)
      setHiddenModels((current) => pruneHiddenModels(current, data.models || []))
      hasSnapshot.current = true
      setError(null)
      setFatal('none')
      failCount.current = 0
      try {
        setSummary(
          await getInferenceMonitoringSummary(summaryHoursRef.current),
        )
      } catch {
        /* headline is optional */
      }
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined
      if (status === 400) {
        setFatal('no-cluster')
        setSnapshot(null)
        hasSnapshot.current = false
      } else if (status === 403) {
        setFatal('proxy')
      } else {
        failCount.current += 1
        if (!hasSnapshot.current) {
          setError(getErrorMessage(err, 'Failed to load model monitoring'))
        }
        if (failCount.current >= MAX_POLL_FAILURES) {
          setPollStopped(true)
          if (pollRef.current) {
            clearInterval(pollRef.current)
            pollRef.current = null
          }
        }
      }
    } finally {
      inFlight.current = false
      setLoading(false)
    }
  }, [])

  const startPolling = useCallback(() => {
    if (pollRef.current) return
    pollRef.current = setInterval(() => {
      void load()
    }, POLL_INTERVAL)
  }, [load])

  useEffect(() => {
    void load()
    startPolling()
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current)
        pollRef.current = null
      }
    }
  }, [load, startPolling])

  useEffect(() => {
    if (!hasSnapshot.current) return
    let cancelled = false
    void getInferenceMonitoringSummary(summaryHours)
      .then((data) => {
        if (!cancelled) setSummary(data)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [summaryHours])

  const resumeLiveUpdates = () => {
    failCount.current = 0
    setPollStopped(false)
    void load()
    startPolling()
  }

  const applyAcknowledgedIssue = (updated: InferenceModelIssue) => {
    setSnapshot((prev) => {
      if (!prev) return prev
      const merge = (issue: InferenceModelIssue | null | undefined) => {
        if (!issue) return issue
        if (issue.id != null && issue.id === updated.id) {
          return { ...issue, ...updated }
        }
        return issue
      }
      return {
        ...prev,
        models: prev.models.map((model) => ({
          ...model,
          performance_issue: merge(model.performance_issue) ?? null,
          performance_issues: (model.performance_issues || []).map(
            (issue) => merge(issue) || issue,
          ),
        })),
      }
    })
  }

  const handleAcknowledge = async (issue: InferenceModelIssue) => {
    if (issue.id == null) return
    const ok = await confirm({
      title: 'Acknowledge issue',
      message:
        `${issue.summary}\n\nThe issue stays visible. Acknowledging records that it was seen.`,
      confirmLabel: 'Acknowledge',
    })
    if (!ok) return
    setAcknowledgingId(issue.id)
    setAckError(null)
    try {
      const updated = await acknowledgeInferenceMonitoringIssue(issue.id)
      applyAcknowledgedIssue(updated)
    } catch (err) {
      setAckError(getErrorMessage(err, 'Failed to acknowledge issue'))
    } finally {
      setAcknowledgingId(null)
    }
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Monitoring</h1>
        </div>
        <div className="page-content">
          <div>Loading model monitoring...</div>
        </div>
      </div>
    )
  }

  if (fatal === 'no-cluster') {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Monitoring</h1>
        </div>
        <div className="inference-empty">
          <h2>No cluster connected</h2>
          <p>Connect a cluster to monitor serving models.</p>
        </div>
      </div>
    )
  }

  const allModels = withPreviewCards(snapshot?.models || [], previewCardCount())
  const searchQ = modelQuery.trim().toLowerCase()
  const pickerModels = searchQ
    ? allModels.filter(
        (model) =>
          model.name.toLowerCase().includes(searchQ) ||
          model.namespace.toLowerCase().includes(searchQ),
      )
    : allModels
  const visibleModels = allModels.filter((model) => {
    const key = modelSubKey(model.namespace, model.name)
    if (hiddenModels.has(key)) return false
    if (!searchQ) return true
    return (
      model.name.toLowerCase().includes(searchQ) ||
      model.namespace.toLowerCase().includes(searchQ)
    )
  })

  const showAllModels = () => {
    setHiddenModels(new Set())
    writeHiddenModels(new Set())
  }

  const toggleModelVisible = (key: string, visible: boolean) => {
    setHiddenModels((current) => {
      const next = new Set(current)
      if (visible) next.delete(key)
      else next.add(key)
      writeHiddenModels(next)
      return next
    })
  }

  const applyFilterPreset = (
    preset: 'all' | 'none' | 'problems' | 'healthy',
  ) => {
    if (preset === 'all') {
      showAllModels()
      return
    }
    const next = new Set<string>()
    for (const model of allModels) {
      const key = modelSubKey(model.namespace, model.name)
      if (preset === 'none') next.add(key)
      else if (preset === 'problems' && performanceLines(model).length === 0) {
        next.add(key)
      } else if (preset === 'healthy' && performanceLines(model).length > 0) {
        next.add(key)
      }
    }
    setHiddenModels(next)
    writeHiddenModels(next)
  }

  const liveStamp = snapshot?.sampled_at
    ? relativeTime(snapshot.sampled_at)
    : ''

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div className="page-header-title-row">
          <h1>Monitoring</h1>
          {isAdmin && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setRulesOpen(true)}
            >
              Alert rules
            </button>
          )}
        </div>
        <p className="page-description">
          Monitor health and performance for models serving in the cluster.
          Charts retain peak values in the selected window so short spikes stay
          visible after traffic stops. Hover a chart point for the exact time
          and value, or open Activity log for a sample-by-sample breakdown.
        </p>
        <div className="inference-monitor-toolbar">
          <LookbackControls
            rangeId={rangeId}
            onRangeId={setRangeId}
            customFrom={customFrom}
            customTo={customTo}
            onCustomFrom={setCustomFrom}
            onCustomTo={setCustomTo}
          />
          {pollStopped ? null : (
            <span className="inference-monitor-live">
              Live{liveStamp ? ` · updated ${liveStamp}` : ''}
            </span>
          )}
        </div>
      </div>

      {summary && !summary.empty && (
        <section className="inference-monitor-headline">
          <div className="inference-monitor-headline-tile">
            <span className="inference-section-meta">
              Finished requests · {summaryWindowLabel}
            </span>
            <strong>{Math.round(summary.total)}</strong>
            <HeadlineSpark values={summary.buckets.map((b) => b.finished)} />
          </div>
          <div className="inference-monitor-headline-tile">
            <span className="inference-section-meta">
              Aborted · {summaryWindowLabel}
            </span>
            <strong>{Math.round(summary.aborted)}</strong>
            <HeadlineSpark values={summary.buckets.map((b) => b.aborted)} />
          </div>
          <div className="inference-monitor-headline-tile">
            <span className="inference-section-meta">Slowest TTFT p95</span>
            <strong>
              {summary.worst_ttft_p95_ms != null
                ? `${Math.round(summary.worst_ttft_p95_ms)} ms`
                : '—'}
            </strong>
            <HeadlineSpark
              values={summary.buckets.map((b) => b.worst_ttft_p95_ms || 0)}
            />
          </div>
          <p className="inference-section-meta">
            Engine-reported finished / aborted / slowest TTFT p95 — not an SLO.
          </p>
        </section>
      )}

      {fatal === 'proxy' && (
        <div className="inference-monitor-banner" role="alert">
          The connected cluster token cannot proxy pod metrics. Grant get/list
          on deployments, services, and pods, plus get on pods/proxy.
        </div>
      )}
      {error && !snapshot && (
        <div className="inference-monitor-banner" role="alert">
          {error}
        </div>
      )}
      {ackError && (
        <div className="inference-monitor-banner" role="alert">
          {ackError}
        </div>
      )}
      {pollStopped && (
        <div className="inference-monitor-banner" role="status">
          Live updates paused after repeated failures.{' '}
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={resumeLiveUpdates}
          >
            Resume live updates
          </button>
        </div>
      )}

      {allModels.length === 0 && fatal !== 'proxy' ? (
        <div className="inference-empty">
          <h2>No serving models discovered</h2>
          <p>
            Deploy a model from Serving, or apply a Deployment labeled{' '}
            <code>weaverai.io/type=inference</code> or{' '}
            <code>app.kubernetes.io/component=inference</code> with a matching
            Service. Uploading weights alone is not enough.
          </p>
        </div>
      ) : (
        <>
          {allModels.length >= 1 ? (
            <>
              <div className="inference-monitor-filter-bar">
                <input
                  type="search"
                  className="form-control inference-monitor-filter-search"
                  value={modelQuery}
                  onChange={(event) => setModelQuery(event.target.value)}
                  placeholder="Search models…"
                  aria-label="Search models"
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => applyFilterPreset('all')}
                >
                  All
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => applyFilterPreset('none')}
                >
                  None
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => applyFilterPreset('problems')}
                >
                  Problems
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => applyFilterPreset('healthy')}
                >
                  Healthy
                </button>
              </div>
              <div
                className="inference-monitor-filter"
                role="group"
                aria-label="Models to show"
              >
                {pickerModels.map((model) => {
                  const key = modelSubKey(model.namespace, model.name)
                  return (
                    <label key={key} className="inference-monitor-filter-item">
                      <input
                        type="checkbox"
                        checked={!hiddenModels.has(key)}
                        onChange={(event) =>
                          toggleModelVisible(key, event.target.checked)
                        }
                      />
                      {model.name}
                    </label>
                  )
                })}
              </div>
            </>
          ) : null}
          {visibleModels.length ? (
            <div className="inference-monitor-grid">
              {visibleModels.map((model) => (
                <ModelCard
                  key={`${model.namespace}/${model.name}`}
                  model={model}
                  rangeId={rangeId}
                  customFrom={customFrom}
                  customTo={customTo}
                  isAdmin={isAdmin}
                  acknowledgingId={acknowledgingId}
                  onAcknowledge={(issue) => void handleAcknowledge(issue)}
                />
              ))}
            </div>
          ) : (
            <div className="inference-empty">
              <h2>
                {searchQ
                  ? `No models match “${modelQuery.trim()}”`
                  : 'No models selected'}
              </h2>
              <p>
                {searchQ
                  ? 'Try another search, or clear the filter to show serving models.'
                  : 'Check a model above to show it on the overview.'}
              </p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setModelQuery('')
                  showAllModels()
                }}
              >
                Show all models
              </button>
            </div>
          )}
        </>
      )}
      {rulesOpen && (
        <AlertRulesWindow
          models={allModels.map((model) => ({
            namespace: model.namespace,
            name: model.name,
          }))}
          onClose={() => setRulesOpen(false)}
        />
      )}
    </div>
  )
}


export default InferenceMonitoring
