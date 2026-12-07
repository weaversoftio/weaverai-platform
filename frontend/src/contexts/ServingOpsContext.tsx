import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { getModelUploadOperations } from '@/services/api'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import type { ModelImportOperation } from '@/types/domain'

// Fast while an import is running/queued, slow when idle (see adaptivePoll).
const ACTIVE_POLL_MS = 8000
const IDLE_POLL_MS = 60000
const HIDDEN_KEY = 'weaverai.serving.hidden-ops'

type ServingOpsContextValue = {
  live: ModelImportOperation[]
  visible: ModelImportOperation[]
  runningCount: number
  failedCount: number
  hide: (id: number) => void
}

const ServingOpsContext = createContext<ServingOpsContextValue | null>(null)

function readHidden(): Set<number> {
  try {
    const raw = window.localStorage.getItem(HIDDEN_KEY)
    if (!raw) return new Set()
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(parsed.filter((n): n is number => typeof n === 'number'))
  } catch {
    return new Set()
  }
}

export function ServingOpsProvider({ children }: { children: ReactNode }) {
  const [live, setLive] = useState<ModelImportOperation[]>([])
  const [hidden, setHidden] = useState<Set<number>>(() => readHidden())

  // Resolves true while something is running/queued; throws on failure so the
  // poller backs off (the strip itself stays quiet on errors).
  const refresh = useCallback(async () => {
    const data = await getModelUploadOperations()
    const ops = data.operations || []
    setLive(ops)
    return ops.some((op) => op.status === 'running' || op.status === 'queued')
  }, [])

  useEffect(
    () =>
      startAdaptivePoll(refresh, {
        activeMs: ACTIVE_POLL_MS,
        idleMs: IDLE_POLL_MS,
      }),
    [refresh],
  )

  const hide = useCallback((id: number) => {
    setHidden((prev) => {
      const next = new Set(prev)
      next.add(id)
      window.localStorage.setItem(HIDDEN_KEY, JSON.stringify([...next]))
      return next
    })
  }, [])

  const visible = useMemo(
    () => live.filter((op) => !hidden.has(op.id)),
    [live, hidden],
  )
  const runningCount = live.filter(
    (op) => op.status === 'running' || op.status === 'queued',
  ).length
  const failedCount = live.filter((op) => op.status === 'failed').length

  const value = useMemo(
    () => ({ live, visible, runningCount, failedCount, hide }),
    [live, visible, runningCount, failedCount, hide],
  )

  return (
    <ServingOpsContext.Provider value={value}>
      {children}
    </ServingOpsContext.Provider>
  )
}

export function useServingOps() {
  return useContext(ServingOpsContext)
}
