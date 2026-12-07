import { describe, it, expect } from 'vitest'
import { render } from '@testing-library/react'
import Sparkline from './Sparkline'
import { sparklinePaths } from './sparklinePaths'

describe('sparklinePaths', () => {
  it('needs at least two values', () => {
    expect(sparklinePaths([], [0, 1])).toBeNull()
    expect(sparklinePaths([0.5], [0, 1])).toBeNull()
  })

  it('draws a line and a closed area from the first to the last point', () => {
    const p = sparklinePaths([0, 0.5, 1], [0, 1], 100, 30)!
    expect(p.line.startsWith('M')).toBe(true)
    expect(p.area.endsWith('Z')).toBe(true)
    expect(p.area).toContain('L100,30') // back down to the baseline at the right edge
  })

  it('puts a full series near the top and an empty one near the bottom', () => {
    const top = sparklinePaths([1, 1], [0, 1], 100, 30, 2)!
    const bottom = sparklinePaths([0, 0], [0, 1], 100, 30, 2)!
    expect(top.line).toMatch(/^M0,2(\.0+)?\b/)
    expect(bottom.line).toMatch(/^M0,28(\.0+)?\b/)
  })

  it('clamps values outside the domain and survives a flat domain', () => {
    const p = sparklinePaths([-5, 9], [0, 1], 100, 30, 2)!
    const ys = [...p.line.matchAll(/,(-?[\d.]+)/g)].map((m) => Number(m[1]))
    expect(Math.min(...ys)).toBeGreaterThanOrEqual(2)
    expect(Math.max(...ys)).toBeLessThanOrEqual(28)
    expect(sparklinePaths([3, 3], [3, 3], 100, 30)).not.toBeNull() // no divide-by-zero
  })
})

describe('Sparkline', () => {
  it('renders the curve in the tone colour with an accessible label', () => {
    const { container } = render(
      <Sparkline
        values={[0.2, 0.9, 0.6]}
        tone="green"
        label="Pods ready, last 3 readings"
      />,
    )
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('role')).toBe('img')
    expect(svg.getAttribute('aria-label')).toBe('Pods ready, last 3 readings')
    expect(svg.className.baseVal).toContain('v2-spark-green')
    expect(container.querySelectorAll('path')).toHaveLength(2)
  })

  it('shows a dotted baseline until there is a trend to draw', () => {
    const { container } = render(<Sparkline values={[0.5]} tone="blue" />)
    const svg = container.querySelector('svg')!
    expect(svg.className.baseVal).toContain('v2-spark-empty')
    expect(container.querySelectorAll('path')).toHaveLength(0)
    expect(container.querySelector('line')).not.toBeNull()
  })
})
