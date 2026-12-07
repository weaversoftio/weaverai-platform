import { useEffect, useState } from 'react'
import { getPodSeries, type PodSeries } from '@/services/api'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import Sparkline, { type SparkTone } from './Sparkline'
import { Skeleton } from './Skeleton'

const POLL_MS = 30000

const formatCpu = (cores: number): string =>
  cores >= 1 ? `${cores.toFixed(2)}` : `${Math.round(cores * 1000)}m`

const formatMem = (bytes: number): string => {
  const mi = bytes / 1024 ** 2
  return mi >= 1024 ? `${(mi / 1024).toFixed(1)}Gi` : `${Math.round(mi)}Mi`
}

/** Tone by share of the limit; blue when there is no limit to compare to. */
const toneFor = (
  current: number | undefined,
  limit: number | null,
): SparkTone => {
  if (current === undefined || !limit) return 'blue'
  const pct = current / limit
  if (pct >= 0.9) return 'red'
  if (pct >= 0.7) return 'yellow'
  return 'green'
}

function Metric({
  label,
  points,
  request,
  limit,
  format,
}: {
  label: string
  points: [number, number][]
  request: number | null
  limit: number | null
  format: (n: number) => string
}) {
  const values = points.map((p) => p[1])
  const current = values.length ? values[values.length - 1] : undefined
  const tone = toneFor(current, limit)
  const domain: [number, number] | undefined = limit ? [0, limit] : undefined
  return (
    <div className="v2-res-metric">
      <span className="v2-res-label">{label}</span>
      <div className="v2-res-spark">
        <Sparkline
          values={values}
          tone={tone}
          domain={domain}
          label={`${label} usage, last readings`}
        />
      </div>
      <span className="v2-res-now">
        {current === undefined ? '-' : format(current)}
      </span>
      <span className="v2-res-reqlim">
        {request != null ? format(request) : '-'}/
        {limit != null ? format(limit) : '-'}
      </span>
    </div>
  )
}

/** CPU and memory per pod, drawn from the monitoring stack's history. */
export default function PodResources({
  namespace,
  podNames,
}: {
  namespace: string | null | undefined
  podNames: string[]
}) {
  const [data, setData] = useState<PodSeries[] | null>(null)
  const [available, setAvailable] = useState(true)
  const [failed, setFailed] = useState(false)
  const key = podNames.join(',')

  useEffect(() => {
    if (!namespace || !key) return undefined
    return startAdaptivePoll(
      async () => {
        try {
          const res = await getPodSeries(namespace, key.split(','), 30)
          setAvailable(res.available)
          setData(res.pods ?? [])
          setFailed(false)
        } catch (err) {
          setFailed(true)
          throw err
        }
        return false
      },
      { activeMs: POLL_MS, idleMs: POLL_MS },
    )
  }, [namespace, key])

  return (
    <section className="v2-pods v2-res" aria-label="Resources">
      <div className="v2-pods-head">
        <h2>Resources</h2>
        <span className="v2-pods-summary">last 30 min</span>
      </div>
      {data === null && !failed ? (
        <div
          className="v2-skeleton-lines"
          role="status"
          aria-busy="true"
          aria-label="Loading resources"
        >
          <Skeleton w="100%" h={44} radius={6} />
        </div>
      ) : !available || data === null || data.length === 0 ? (
        <p className="v2-res-note">Install monitoring to see resource usage</p>
      ) : (
        <ul className="v2-pods-list">
          {data.map((p) => (
            <li className="v2-res-row" key={p.pod}>
              <span className="v2-res-pod">{p.pod}</span>
              <Metric
                label="CPU"
                points={p.cpu}
                request={p.cpu_request}
                limit={p.cpu_limit}
                format={formatCpu}
              />
              <Metric
                label="Memory"
                points={p.mem}
                request={p.mem_request}
                limit={p.mem_limit}
                format={formatMem}
              />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
