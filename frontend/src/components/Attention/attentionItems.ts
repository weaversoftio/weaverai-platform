import type { AppHealth } from '@/services/api'
import type { CatalogComponent, MonitoringAttentionItem } from '@/types/domain'
import { appPath } from '@/v2/appUi'

export type AttentionSeverity = 'red' | 'yellow'

/** One thing that needs the user's attention, whatever its source. */
export interface AttentionItem {
  id: string
  severity: AttentionSeverity
  title: string
  detail: string
  /** In-app path (resolved against the router basename, so V1 and V2 both work). */
  to: string
  source: 'app' | 'serving'
}

/**
 * A "Starting" app is normal for a while during every deploy: only surface it
 * once it has been not ready for this long. Failing apps show immediately.
 */
export const YELLOW_GRACE_MS = 120_000

/** When each app first stopped being green in this session (red/yellow only). */
export function updateFirstSeen(
  prev: Record<string, number>,
  health: Record<string, AppHealth> | null,
  now: number,
): Record<string, number> {
  if (!health) return prev
  const next: Record<string, number> = {}
  for (const [name, h] of Object.entries(health)) {
    if (h.level === 'red' || h.level === 'yellow')
      next[name] = prev[name] ?? now
  }
  return next
}

/** "2/3 pods ready · 1 failing · ImagePullBackOff" */
export function appHealthDetail(h: AppHealth): string {
  return `${h.ready}/${h.total} pods ready${h.failing > 0 ? ` · ${h.failing} failing` : ''}${h.reason ? ` · ${h.reason}` : ''}`
}

export function appAttentionItems(
  apps: CatalogComponent[],
  health: Record<string, AppHealth> | null,
  firstSeen: Record<string, number>,
  now: number,
): AttentionItem[] {
  if (!health) return []
  const items: AttentionItem[] = []
  for (const app of apps) {
    const h = health[app.name]
    if (!h) continue
    if (
      h.level === 'yellow' &&
      now - (firstSeen[app.name] ?? now) < YELLOW_GRACE_MS
    ) {
      continue
    }
    if (h.level !== 'red' && h.level !== 'yellow') continue
    items.push({
      id: `app:${app.name}`,
      severity: h.level,
      title: app.app_name || app.name,
      detail: appHealthDetail(h),
      to: appPath(app),
      source: 'app',
    })
  }
  return items
}

export function servingAttentionItems(
  items: MonitoringAttentionItem[],
): AttentionItem[] {
  return items.map((it) => ({
    id: `serving:${it.source}:${it.id ?? it.operation_id ?? it.deployment_name ?? it.name}`,
    severity: it.status === 'failed' ? 'red' : 'yellow',
    title: it.name,
    detail: it.summary,
    to: '/inference/monitoring',
    source: 'serving',
  }))
}

const RANK: Record<AttentionSeverity, number> = { red: 0, yellow: 1 }

/** Failing first, then by title. */
export function sortItems(items: AttentionItem[]): AttentionItem[] {
  return [...items].sort(
    (a, b) =>
      RANK[a.severity] - RANK[b.severity] || a.title.localeCompare(b.title),
  )
}

export function severityOf(items: AttentionItem[]): AttentionSeverity | null {
  if (items.some((i) => i.severity === 'red')) return 'red'
  return items.length ? 'yellow' : null
}
