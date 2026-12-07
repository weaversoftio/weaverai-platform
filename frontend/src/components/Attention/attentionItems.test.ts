import { describe, it, expect } from 'vitest'
import type { AppHealth } from '@/services/api'
import type { CatalogComponent, MonitoringAttentionItem } from '@/types/domain'
import {
  YELLOW_GRACE_MS,
  appAttentionItems,
  servingAttentionItems,
  severityOf,
  sortItems,
  updateFirstSeen,
} from './attentionItems'

const app = (name: string, extra = {}): CatalogComponent => ({
  name,
  app_name: name.toUpperCase(),
  category: 'custom',
  status: 'installed',
  ...extra,
})
const h = (level: AppHealth['level'], ready = 1, total = 1, failing = 0) =>
  ({ ready, total, failing, level, namespace: 'apps' }) as AppHealth

describe('updateFirstSeen', () => {
  it('records when an app first stopped being green and forgets it once it recovers', () => {
    let seen = updateFirstSeen({}, { a: h('yellow'), b: h('green') }, 1000)
    expect(seen).toEqual({ a: 1000 })
    seen = updateFirstSeen(seen, { a: h('yellow'), b: h('red') }, 5000)
    expect(seen).toEqual({ a: 1000, b: 5000 }) // a keeps its first time
    seen = updateFirstSeen(seen, { a: h('green'), b: h('red') }, 9000)
    expect(seen).toEqual({ b: 5000 })
  })

  it('keeps the previous map until health has been loaded', () => {
    expect(updateFirstSeen({ a: 1 }, null, 99)).toEqual({ a: 1 })
  })
})

describe('appAttentionItems', () => {
  const apps = [app('ok'), app('bad'), app('slow')]

  it('shows a failing app at once, with ready/failing counts and a link to its page', () => {
    const items = appAttentionItems(
      apps,
      { ok: h('green'), bad: h('red', 2, 3, 1), slow: h('green') },
      {},
      1000,
    )
    expect(items).toEqual([
      {
        id: 'app:bad',
        severity: 'red',
        title: 'BAD',
        detail: '2/3 pods ready · 1 failing',
        to: '/categories/custom/bad',
        source: 'app',
      },
    ])
  })

  it('adds the top reason to the detail line', () => {
    const items = appAttentionItems(
      apps,
      {
        bad: { ...h('red', 2, 3, 1), reason: 'ImagePullBackOff' },
        ok: h('green'),
        slow: h('green'),
      },
      {},
      1000,
    )
    expect(items[0].detail).toBe(
      '2/3 pods ready · 1 failing · ImagePullBackOff',
    )
  })

  it('hides a "Starting" app until it has been not-ready for the grace period', () => {
    const health = { ok: h('green'), bad: h('green'), slow: h('yellow', 0, 1) }
    expect(appAttentionItems(apps, health, { slow: 1000 }, 1000)).toEqual([])
    expect(
      appAttentionItems(
        apps,
        health,
        { slow: 1000 },
        1000 + YELLOW_GRACE_MS - 1,
      ),
    ).toEqual([])
    const shown = appAttentionItems(
      apps,
      health,
      { slow: 1000 },
      1000 + YELLOW_GRACE_MS,
    )
    expect(shown).toHaveLength(1)
    expect(shown[0]).toMatchObject({
      severity: 'yellow',
      detail: '0/1 pods ready',
    })
  })

  it('ignores unknown apps and apps without health yet', () => {
    expect(appAttentionItems(apps, { ok: h('unknown') }, {}, 1)).toEqual([])
    expect(appAttentionItems(apps, null, {}, 1)).toEqual([])
  })
})

describe('servingAttentionItems', () => {
  const item = (extra: Partial<MonitoringAttentionItem>) =>
    ({
      source: 'deploy',
      name: 'llama',
      summary: 'Deployment failed',
      status: 'failed',
      ...extra,
    }) as MonitoringAttentionItem

  it('maps failed items to red and others to yellow, all linking to Serving monitoring', () => {
    const items = servingAttentionItems([
      item({ id: 1 }),
      item({
        source: 'issue',
        id: 2,
        name: 'qwen',
        summary: 'High latency',
        status: 'open',
      }),
    ])
    expect(items.map((i) => [i.severity, i.title, i.detail, i.to])).toEqual([
      ['red', 'llama', 'Deployment failed', '/inference/monitoring'],
      ['yellow', 'qwen', 'High latency', '/inference/monitoring'],
    ])
    expect(new Set(items.map((i) => i.id)).size).toBe(2)
  })
})

describe('sortItems / severityOf', () => {
  it('puts red first, then yellow, then by title; reports the worst severity', () => {
    const mk = (title: string, severity: 'red' | 'yellow') => ({
      id: title,
      title,
      severity,
      detail: '',
      to: '/',
      source: 'app' as const,
    })
    const sorted = sortItems([
      mk('b', 'yellow'),
      mk('z', 'red'),
      mk('a', 'yellow'),
    ])
    expect(sorted.map((i) => i.title)).toEqual(['z', 'a', 'b'])
    expect(severityOf(sorted)).toBe('red')
    expect(severityOf([mk('a', 'yellow')])).toBe('yellow')
    expect(severityOf([])).toBeNull()
  })
})
