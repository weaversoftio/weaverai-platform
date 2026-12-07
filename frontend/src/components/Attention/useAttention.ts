import { useEffect, useMemo, useState } from 'react'
import { getInferenceMonitoringAttention } from '@/services/api'
import { useCatalogData } from '@/contexts/CatalogDataContext'
import { filterInstalled } from '@/v2/installedApps'
import { useAppHealth } from '@/v2/useAppHealth'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import type { MonitoringAttentionItem } from '@/types/domain'
import {
  appAttentionItems,
  servingAttentionItems,
  sortItems,
  updateFirstSeen,
  type AttentionItem,
} from './attentionItems'

/** How often "Starting" apps are re-checked against the grace period. */
const TICK_MS = 15_000

/**
 * Everything that needs the user's attention, from app pod health (the same
 * rule the Overview uses) and Serving monitoring. Source failures (e.g. a viewer
 * without access) just leave that source empty.
 */
export function useAttention(): { items: AttentionItem[] } {
  const { componentsWithUI } = useCatalogData()
  const apps = useMemo(
    () => filterInstalled(componentsWithUI),
    [componentsWithUI],
  )
  const names = useMemo(() => apps.map((a) => a.name).sort(), [apps])
  const { health } = useAppHealth(names)

  const [serving, setServing] = useState<MonitoringAttentionItem[]>([])
  useEffect(
    () =>
      startAdaptivePoll(
        async () => {
          const res = await getInferenceMonitoringAttention()
          const list = res?.items ?? []
          setServing(list)
          return list.length > 0
        },
        { activeMs: 30_000, idleMs: 60_000 },
      ),
    [],
  )

  const [firstSeen, setFirstSeen] = useState<Record<string, number>>({})
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = Date.now()
    setFirstSeen((prev) => updateFirstSeen(prev, health, t))
    setNow(t)
  }, [health])

  const waiting = Object.keys(firstSeen).length > 0
  useEffect(() => {
    if (!waiting) return undefined
    const id = setInterval(() => setNow(Date.now()), TICK_MS)
    return () => clearInterval(id)
  }, [waiting])

  const items = useMemo(
    () =>
      sortItems([
        ...appAttentionItems(apps, health, firstSeen, now),
        ...servingAttentionItems(serving),
      ]),
    [apps, health, firstSeen, now, serving],
  )
  return { items }
}
