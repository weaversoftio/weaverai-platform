const fmt = (n: number) => Number(n.toFixed(2))

/**
 * Smooth line + closed area for a series, scaled into a W x H box. `domain` is
 * the fixed value range (so a steady 100% stays a flat line at the top instead
 * of being stretched into noise).
 */
export function sparklinePaths(
  values: number[],
  domain: [number, number],
  w = 100,
  h = 32,
  pad = 2,
): { line: string; area: string } | null {
  if (values.length < 2) return null
  const [lo, hi] = domain
  const span = hi - lo || 1
  const pts = values.map((v, i) => {
    const clamped = Math.min(hi, Math.max(lo, v))
    const x = (i / (values.length - 1)) * w
    const y = h - pad - ((clamped - lo) / span) * (h - 2 * pad)
    return [fmt(x), fmt(y)] as const
  })
  let line = `M${pts[0][0]},${pts[0][1]}`
  for (let i = 1; i < pts.length; i++) {
    const [px, py] = pts[i - 1]
    const [x, y] = pts[i]
    const mx = fmt((px + x) / 2)
    line += ` Q${px},${py} ${mx},${fmt((py + y) / 2)}`
  }
  const last = pts[pts.length - 1]
  line += ` T${last[0]},${last[1]}`
  const area = `${line} L${w},${h} L0,${h} Z`
  return { line, area }
}
