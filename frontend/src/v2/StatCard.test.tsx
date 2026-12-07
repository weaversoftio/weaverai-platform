import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import StatCard from './StatCard'

const icon = <span data-testid="icon" />

describe('StatCard', () => {
  it('shows the label, value, sub-line and icon, tinted by its tone', () => {
    const { container } = render(
      <StatCard
        label="Apps healthy"
        value="22/24"
        sub="1 need attention"
        tone="yellow"
        icon={icon}
      />,
    )
    expect(screen.getByText('Apps healthy')).toBeInTheDocument()
    expect(screen.getByText('22/24')).toBeInTheDocument()
    expect(screen.getByText('1 need attention')).toBeInTheDocument()
    expect(screen.getByTestId('icon')).toBeInTheDocument()
    expect(container.firstElementChild!.className).toContain('v2-stat-yellow')
  })

  it('draws the trend with its description when there is a series', () => {
    render(
      <StatCard
        label="Pods running"
        value="3/4"
        icon={icon}
        series={[0.5, 0.75, 0.75]}
        trendLabel="Pods ready across apps, last 3 readings"
      />,
    )
    expect(
      screen.getByRole('img', {
        name: 'Pods ready across apps, last 3 readings',
      }),
    ).toBeInTheDocument()
  })

  it('has no trend when no series is given (e.g. Nodes)', () => {
    const { container } = render(
      <StatCard label="Nodes" value="3" icon={icon} />,
    )
    expect(container.querySelector('svg.v2-spark')).toBeNull()
  })

  it('draws no curve for a flat or single-reading series', () => {
    const { container, rerender } = render(
      <StatCard label="Apps" value="3" icon={icon} series={[1, 1, 1]} />,
    )
    expect(container.querySelector('.v2-stat-trend')).toBeNull()
    rerender(<StatCard label="Apps" value="3" icon={icon} series={[1]} />)
    expect(container.querySelector('.v2-stat-trend')).toBeNull()
  })

  it('shows a skeleton instead of the numbers while loading', () => {
    const { container } = render(
      <StatCard label="Nodes" value="3" sub="Healthy" icon={icon} loading />,
    )
    expect(screen.queryByText('3')).toBeNull()
    expect(container.querySelectorAll('.v2-skeleton').length).toBeGreaterThan(0)
    expect(screen.getByText('Nodes')).toBeInTheDocument()
  })
})
