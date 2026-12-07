import { describe, it, expect } from 'vitest'
import type { PodDiagnosis } from '@/types/domain'
import {
  buildAttentionQuestion,
  buildBasicPodQuestion,
  buildPodQuestion,
} from './podQuestion'

const diag = (over: Partial<PodDiagnosis> = {}): PodDiagnosis => ({
  pod: 'acmeops-1',
  namespace: 'apps',
  phase: 'Pending',
  headline: "Can't pull the image",
  hint: 'Check that the tag exists.',
  detail: 'Back-off pulling image "reg/app:9"',
  reason: 'ImagePullBackOff',
  containers: [],
  conditions: [],
  events: [
    {
      type: 'Warning',
      reason: 'Failed',
      message: 'Failed to pull image',
      count: 3,
      last_seen: null,
    },
    {
      type: 'Normal',
      reason: 'Pulling',
      message: 'Pulling image',
      count: 1,
      last_seen: null,
    },
  ],
  ...over,
})

describe('buildPodQuestion', () => {
  it('names the app, pod, namespace and the problem found', () => {
    const q = buildPodQuestion({ app: 'acmeops', diagnosis: diag() })
    expect(q).toContain('"acmeops-1"')
    expect(q).toContain('"acmeops"')
    expect(q).toContain('namespace apps')
    expect(q).toContain('Pending (ImagePullBackOff)')
    expect(q).toContain("Can't pull the image")
    expect(q).toContain('Back-off pulling image "reg/app:9"')
    expect(q).toContain('Check that the tag exists.')
  })

  it('lists the recent events, marking repeats', () => {
    const q = buildPodQuestion({ app: 'acmeops', diagnosis: diag() })
    expect(q).toContain('- Warning Failed: Failed to pull image (x3)')
    expect(q).toContain('- Normal Pulling: Pulling image')
  })

  it('keeps only the five newest events and skips the section when there are none', () => {
    const many = Array.from({ length: 8 }, (_, i) => ({
      type: 'Warning',
      reason: `R${i}`,
      message: `m${i}`,
      count: 1,
      last_seen: null,
    }))
    const q = buildPodQuestion({ app: 'a', diagnosis: diag({ events: many }) })
    expect(q).toContain('R4')
    expect(q).not.toContain('R5')
    expect(
      buildPodQuestion({ app: 'a', diagnosis: diag({ events: [] }) }),
    ).not.toContain('Recent events')
  })

  it('asks for the cause and a safe fix, and says not to change anything unasked', () => {
    const q = buildPodQuestion({ app: 'a', diagnosis: diag() })
    expect(q).toMatch(/most likely cause/i)
    expect(q).toMatch(/don't change anything/i)
  })

  it('works without a reason, hint or detail', () => {
    const q = buildPodQuestion({
      app: 'a',
      diagnosis: diag({ reason: null, hint: null, detail: '' }),
    })
    expect(q).toContain('Status: Pending.')
    expect(q).not.toContain('()')
  })
})

describe('buildBasicPodQuestion', () => {
  it('uses only what the pod row knows', () => {
    const q = buildBasicPodQuestion({
      app: 'acmeops',
      pod: {
        name: 'acmeops-1',
        status: 'Pending',
        reason: 'ImagePullBackOff',
        namespace: 'apps',
      },
    })
    expect(q).toContain('"acmeops-1"')
    expect(q).toContain('"acmeops"')
    expect(q).toContain('namespace apps')
    expect(q).toContain('Pending (ImagePullBackOff)')
    expect(q).toMatch(/don't change anything/i)
  })

  it('copes with a pod without status, reason or namespace', () => {
    const q = buildBasicPodQuestion({ app: 'a', pod: { name: 'p' } })
    expect(q).toContain('Status: Unknown.')
    expect(q).not.toContain('()')
    expect(q).not.toContain('undefined')
  })
})

describe('buildAttentionQuestion', () => {
  it('asks about a failing app with its pod counts and reason', () => {
    const q = buildAttentionQuestion({
      title: 'acmeops',
      detail: '2/3 pods ready · 1 failing · ImagePullBackOff',
      severity: 'red',
      source: 'app',
    })
    expect(q).toContain('"acmeops"')
    expect(q).toContain('failing')
    expect(q).toContain('2/3 pods ready · 1 failing · ImagePullBackOff')
    expect(q).toMatch(/most likely cause/i)
    expect(q).toMatch(/don't change anything/i)
  })

  it('words a not-ready app and a serving problem differently', () => {
    const app = buildAttentionQuestion({
      title: 'x',
      detail: '0/1 pods ready · Pending',
      severity: 'yellow',
      source: 'app',
    })
    expect(app).toContain('not ready')
    const serving = buildAttentionQuestion({
      title: 'llama',
      detail: 'Deployment failed',
      severity: 'red',
      source: 'serving',
    })
    expect(serving).toContain('Serving monitoring')
    expect(serving).toContain('"llama"')
    expect(serving).toContain('Deployment failed')
  })
})
