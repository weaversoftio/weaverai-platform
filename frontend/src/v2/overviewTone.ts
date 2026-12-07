export type StatTone = 'green' | 'yellow' | 'red' | 'blue'

/** Apps healthy: undefined (neutral) until health has loaded. */
export const appsTone = (
  loaded: boolean,
  red: number,
  attention: number,
): StatTone | undefined =>
  !loaded ? undefined : red > 0 ? 'red' : attention > 0 ? 'yellow' : 'green'

/** Needs attention: green when nothing needs it, so it is not a permanent red slot. */
export const attentionTone = appsTone

/** Pods running: blue unless some are pending (amber) or failed (red). */
export const podsTone = (pods: {
  pending: number
  failed: number
}): StatTone => (pods.failed > 0 ? 'red' : pods.pending > 0 ? 'yellow' : 'blue')

/**
 * Value range for a trend: a ratio is zoomed to 0.1 below its lowest reading
 * (so small changes are visible) and capped at 1; a count is 0..max. Never flat.
 */
export const seriesDomain = (
  kind: 'ratio' | 'count',
  values: number[],
): [number, number] =>
  kind === 'ratio'
    ? [values.length ? Math.max(0, Math.min(...values) - 0.1) : 0, 1]
    : [0, Math.max(1, ...values)]
