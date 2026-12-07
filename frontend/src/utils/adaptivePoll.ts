/**
 * Polling that stays cheap when nothing is happening.
 *
 * - runs only while the tab is visible (resumes immediately on return);
 * - fast interval while `task` reports activity or after a "changed" signal,
 *   slow interval otherwise;
 * - exponential back-off while the task throws;
 * - never overlaps two runs of the task.
 */
export const OPS_CHANGED_EVENT = 'model-operations-changed'

/** Ask all adaptive pollers to refresh now and poll fast for a while. */
export const notifyOperationsChanged = (): void => {
  window.dispatchEvent(new Event(OPS_CHANGED_EVENT))
}

interface Options {
  /** Interval while something is active (ms). */
  activeMs: number
  /** Interval while idle (ms). */
  idleMs: number
  /** Upper bound for the error back-off (ms). Default 60 s. */
  maxBackoffMs?: number
  /** How long a "changed" signal keeps polling fast (ms). Default 2 min. */
  boostMs?: number
  /** Event that triggers an immediate run + fast window. */
  changedEvent?: string
}

/**
 * Start polling. `task` resolves to true while there is ongoing activity.
 * Returns a stop function.
 */
export function startAdaptivePoll(
  task: () => Promise<boolean>,
  {
    activeMs,
    idleMs,
    maxBackoffMs = 60000,
    boostMs = 120000,
    changedEvent = OPS_CHANGED_EVENT,
  }: Options,
): () => void {
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let inFlight = false
  let failures = 0
  let boostUntil = 0

  const clear = () => {
    if (timer) clearTimeout(timer)
    timer = undefined
  }
  const hidden = () => document.visibilityState === 'hidden'

  const schedule = (ms: number) => {
    clear()
    if (!stopped && !hidden()) timer = setTimeout(run, ms)
  }

  async function run() {
    if (stopped || inFlight) return
    if (hidden()) {
      clear() // resumed by visibilitychange
      return
    }
    inFlight = true
    let next: number
    try {
      const active = await task()
      failures = 0
      next = active || Date.now() < boostUntil ? activeMs : idleMs
    } catch {
      failures += 1
      next = Math.min(activeMs * 2 ** failures, maxBackoffMs)
    } finally {
      inFlight = false
    }
    if (!stopped) schedule(next)
  }

  const onVisibility = () => {
    if (!hidden()) {
      clear()
      void run()
    }
  }
  const onChanged = () => {
    boostUntil = Date.now() + boostMs
    clear()
    void run()
  }

  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener(changedEvent, onChanged)
  void run()

  return () => {
    stopped = true
    clear()
    document.removeEventListener('visibilitychange', onVisibility)
    window.removeEventListener(changedEvent, onChanged)
  }
}
