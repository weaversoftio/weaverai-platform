import { useMemo, useSyncExternalStore } from 'react'
import type { AppHealth } from '@/services/api'
import type { Level } from './appUi'

/** One health reading for one app: how much of it is ready, and its level. */
export interface AppSample {
  t: number
  /** ready / total pods, 0..1 (0 when there are no pods). */
  r: number
  level: Level
}

/** One reading across all apps. */
export interface AggregateSample {
  t: number
  /** Share of apps that are green, 0..1. */
  healthy: number
  /** Number of apps that are failing or not ready. */
  attention: number
  /** Pods ready across the apps, 0..1. */
  pods: number
}

const KEY = 'waip_health_history_v1'
/** At most one reading per this long, however many pollers run. */
export const MIN_GAP_MS = 30_000
export const MAX_SAMPLES = 30
export const MAX_AGE_MS = 60 * 60_000

interface State {
  apps: Record<string, AppSample[]>
  all: AggregateSample[]
  lastT: number
}

const empty = (): State => ({ apps: {}, all: [], lastT: 0 })

const load = (): State => {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return empty()
    const parsed = JSON.parse(raw) as Partial<State>
    if (
      !parsed ||
      typeof parsed !== 'object' ||
      !parsed.apps ||
      !Array.isArray(parsed.all)
    ) {
      return empty()
    }
    return {
      apps: parsed.apps,
      all: parsed.all,
      lastT: Number(parsed.lastT) || 0,
    }
  } catch {
    return empty()
  }
}

let state: State = load()
let version = 0
const listeners = new Set<() => void>()

const notify = () => {
  version += 1
  listeners.forEach((l) => l())
}

const persist = () => {
  try {
    localStorage.setItem(KEY, JSON.stringify(state))
  } catch {
    /* storage unavailable: keep the in-memory history */
  }
}

const trim = <T extends { t: number }>(list: T[], now: number): T[] =>
  list.filter((s) => now - s.t <= MAX_AGE_MS).slice(-MAX_SAMPLES)

/**
 * Record the latest health of every app. Returns false when it was too soon
 * after the previous reading (several pollers feed this) or there was nothing
 * to record.
 */
export function recordHealth(
  health: Record<string, AppHealth>,
  now = Date.now(),
): boolean {
  const names = Object.keys(health)
  if (names.length === 0) return false
  if (now - state.lastT < MIN_GAP_MS) return false

  const apps: Record<string, AppSample[]> = {}
  let green = 0
  let attention = 0
  let ready = 0
  let total = 0
  for (const name of names) {
    const a = health[name]
    const sample: AppSample = {
      t: now,
      r: a.total > 0 ? a.ready / a.total : 0,
      level: a.level,
    }
    apps[name] = trim([...(state.apps[name] ?? []), sample], now)
    if (a.level === 'green') green += 1
    if (a.level === 'red' || a.level === 'yellow') attention += 1
    ready += a.ready
    total += a.total
  }
  const agg: AggregateSample = {
    t: now,
    healthy: green / names.length,
    attention,
    pods: total > 0 ? ready / total : 0,
  }
  state = { apps, all: trim([...state.all, agg], now), lastT: now }
  persist()
  notify()
  return true
}

export const appSeries = (name: string): AppSample[] => state.apps[name] ?? []
export const aggregateSeries = (): AggregateSample[] => state.all

/** Test helpers. */
export function resetHealthHistory(): void {
  state = empty()
  notify()
}
export function reloadHealthHistory(): void {
  state = load()
  notify()
}

const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => {
    listeners.delete(l)
  }
}

/** Live history for rendering sparklines; re-renders when a reading is added. */
export function useHealthHistory() {
  const v = useSyncExternalStore(subscribe, () => version)
  return useMemo(
    () => ({ app: appSeries, aggregate: aggregateSeries() }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [v],
  )
}
