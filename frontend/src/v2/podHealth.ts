import type { Pod } from '@/types/domain'

export type PodLevel = 'green' | 'yellow' | 'red' | 'done'

const BAD_POD = /crash|error|fail|imagepull|backoff|evict|oomkill/i

/** "1/1" -> fully ready; "0/1" or "1/2" -> not. */
export const podFullyReady = (ready: unknown): boolean => {
  if (typeof ready === 'boolean') return ready
  const m = /^(\d+)\/(\d+)$/.exec(String(ready ?? ''))
  return m !== null && Number(m[2]) > 0 && m[1] === m[2]
}

/** done = finished Job pod; red = failing; green = Running and fully ready. */
export const podLevel = (pod: Pod): PodLevel => {
  const status = pod.status ?? ''
  if (status === 'Succeeded') return 'done'
  if (BAD_POD.test(status) || BAD_POD.test(pod.reason ?? '')) return 'red'
  return status === 'Running' && podFullyReady(pod.ready) ? 'green' : 'yellow'
}

const ORDER: Record<PodLevel, number> = { red: 0, yellow: 1, green: 2, done: 3 }

/** Problems first, then by name. */
export const sortPods = (pods: Pod[]): Pod[] =>
  [...pods].sort(
    (a, b) =>
      ORDER[podLevel(a)] - ORDER[podLevel(b)] || a.name.localeCompare(b.name),
  )
