import type { ReactNode } from 'react'
import { Skeleton } from './Skeleton'
import Sparkline from './Sparkline'
import type { StatTone } from './overviewTone'

/** A flat or one-point series says nothing: no curve. */
const hasTrend = (v: number[]) =>
  v.length > 1 && Math.max(...v) - Math.min(...v) > 1e-9

interface Props {
  label: string
  value: string
  sub?: string
  tone?: StatTone
  icon: ReactNode
  /** Trend values (omit when there is no honest history, e.g. Nodes). */
  series?: number[]
  domain?: [number, number]
  /** Describes the curve for screen readers and as a tooltip. */
  trendLabel?: string
  loading?: boolean
}

/** One Overview figure: icon tile, label, value, sub-line and a trend curve. */
export default function StatCard({
  label,
  value,
  sub,
  tone = 'blue',
  icon,
  series,
  domain,
  trendLabel,
  loading,
}: Props) {
  return (
    <div className={`v2-stat v2-stat-${tone}`}>
      <span className="v2-stat-icon" aria-hidden="true">
        {icon}
      </span>
      <div className="v2-stat-body">
        <span className="v2-stat-k">{label}</span>
        {loading ? (
          <>
            <Skeleton w="45%" h={28} />
            <Skeleton w="60%" h={10} />
          </>
        ) : (
          <>
            <span className="v2-stat-v">{value}</span>
            {sub && <span className="v2-stat-sub">{sub}</span>}
          </>
        )}
      </div>
      {!loading && series && hasTrend(series) && (
        <div className="v2-stat-trend" title={trendLabel}>
          <Sparkline
            values={series}
            domain={domain}
            tone={tone}
            label={trendLabel}
          />
        </div>
      )}
    </div>
  )
}
