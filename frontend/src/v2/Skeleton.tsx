import type { CSSProperties } from 'react'

interface SkeletonProps {
  w?: number | string
  h?: number | string
  radius?: number | string
  /** Show a rotating spinner centered inside the placeholder. */
  spinner?: boolean
  className?: string
  style?: CSSProperties
}

/** Shimmering placeholder block; styled in v2.css (scoped to [data-ui='v2']). */
export function Skeleton({
  w = '100%',
  h = 14,
  radius,
  spinner = false,
  className,
  style,
}: SkeletonProps) {
  return (
    <span
      className={`v2-skeleton${spinner ? ' v2-skeleton-spin' : ''}${className ? ` ${className}` : ''}`}
      style={{ width: w, height: h, borderRadius: radius, ...style }}
      aria-hidden="true"
    >
      {spinner && <span className="v2-spinner" />}
    </span>
  )
}

/** Placeholder rows for a sidebar section. */
export function SkeletonNavRows({ count = 2 }: { count?: number }) {
  return (
    <div className="v2-skeleton-nav" role="status" aria-label="Loading">
      {Array.from({ length: count }, (_, i) => (
        <Skeleton key={i} h={12} w={`${70 - i * 12}%`} />
      ))}
    </div>
  )
}
