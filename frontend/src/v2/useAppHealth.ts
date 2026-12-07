import { useCallback, useEffect, useRef, useState } from 'react'
import { getComponentsHealth, type AppHealth } from '@/services/api'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import { recordHealth } from './healthHistory'

/**
 * Live health for a set of apps: one request for all of them, polled fast
 * (10 s) while anything is not green and slowly (30 s) when everything is.
 * Pauses while the tab is hidden.
 */
export function useAppHealth(names: string[]) {
  const [health, setHealth] = useState<Record<string, AppHealth> | null>(null)
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null)
  const namesRef = useRef(names)
  namesRef.current = names
  const key = names.join(',')

  const fetchNow = useCallback(async () => {
    const res = await getComponentsHealth(namesRef.current)
    setHealth(res)
    recordHealth(res)
    setUpdatedAt(new Date())
    return Object.values(res).some((h) => h.level !== 'green')
  }, [])

  useEffect(() => {
    if (!key) {
      setHealth({})
      return undefined
    }
    return startAdaptivePoll(fetchNow, { activeMs: 10000, idleMs: 30000 })
  }, [key, fetchNow])

  const refresh = useCallback(async () => {
    if (namesRef.current.length) await fetchNow()
  }, [fetchNow])

  return { health, updatedAt, refresh }
}
