import type { Pod, PodDiagnosis } from '@/types/domain'

const MAX_EVENTS = 5

const ASK_TAIL =
  "Please explain the most likely cause and the safest way to fix it. Don't change anything until I confirm."

/**
 * The question sent to the Platform Assistant for a stuck pod: what the
 * platform already found, so the assistant starts from the facts.
 */
export function buildPodQuestion({
  app,
  diagnosis,
}: {
  app: string
  diagnosis: PodDiagnosis
}): string {
  const d = diagnosis
  const lines = [
    `Pod "${d.pod}" of the app "${app}" (namespace ${d.namespace}) is not ready.`,
    `Status: ${d.phase ?? 'Unknown'}${d.reason ? ` (${d.reason})` : ''}.`,
    `What the platform found: ${d.headline}${d.detail ? `: ${d.detail}` : ''}`,
  ]
  if (d.hint) lines.push(`Suggested first check: ${d.hint}`)
  if (d.events.length > 0) {
    lines.push('Recent events:')
    for (const e of d.events.slice(0, MAX_EVENTS)) {
      lines.push(
        `- ${e.type} ${e.reason}: ${e.message}${e.count > 1 ? ` (x${e.count})` : ''}`,
      )
    }
  }
  lines.push(ASK_TAIL)
  return lines.join('\n')
}

/** Used when the diagnosis cannot be read: only what the pod row itself shows. */
export function buildBasicPodQuestion({
  app,
  pod,
}: {
  app: string
  pod: Pick<Pod, 'name' | 'status' | 'reason' | 'namespace'>
}): string {
  const ns = pod.namespace ? ` (namespace ${pod.namespace})` : ''
  const reason =
    pod.reason && pod.reason !== pod.status ? ` (${pod.reason})` : ''
  return [
    `Pod "${pod.name}" of the app "${app}"${ns} is not ready.`,
    `Status: ${pod.status ?? 'Unknown'}${reason}.`,
    ASK_TAIL,
  ].join('\n')
}

/** For an attention item (a failing app, or a Serving monitoring problem). */
export function buildAttentionQuestion(item: {
  title: string
  detail: string
  severity: 'red' | 'yellow'
  source: 'app' | 'serving'
}): string {
  const first =
    item.source === 'serving'
      ? `Serving monitoring reports a problem with "${item.title}": ${item.detail}.`
      : `The app "${item.title}" is ${item.severity === 'red' ? 'failing' : 'not ready'}: ${item.detail}.`
  return [first, ASK_TAIL].join('\n')
}
