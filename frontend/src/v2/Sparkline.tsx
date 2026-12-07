import { sparklinePaths } from './sparklinePaths'

export type SparkTone = 'green' | 'yellow' | 'red' | 'blue'

interface Props {
  values: number[]
  tone: SparkTone
  /** Value range; defaults to a 0..1 ratio. */
  domain?: [number, number]
  /** Accessible description of what the curve shows. */
  label?: string
  className?: string
}

/** A small trend curve; a dotted baseline until there are two readings. */
export default function Sparkline({
  values,
  tone,
  domain = [0, 1],
  label,
  className = '',
}: Props) {
  const paths = sparklinePaths(values, domain)
  const common = {
    viewBox: '0 0 100 32',
    preserveAspectRatio: 'none' as const,
    role: label ? 'img' : 'presentation',
    'aria-label': label,
  }
  if (!paths) {
    return (
      <svg
        {...common}
        className={`v2-spark v2-spark-empty v2-spark-${tone} ${className}`.trim()}
      >
        <line x1="0" y1="26" x2="100" y2="26" />
      </svg>
    )
  }
  return (
    <svg
      {...common}
      className={`v2-spark v2-spark-${tone} ${className}`.trim()}
    >
      <path className="v2-spark-area" d={paths.area} />
      <path className="v2-spark-line" d={paths.line} />
    </svg>
  )
}
