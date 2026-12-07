import axios from 'axios'
import { api } from './client'

/**
 * Kubernetes permissions and isolation checks (`/api/security-audit`,
 * admin-only): static posture findings, risk acceptance, and the manual
 * network isolation (connectivity) test.
 */

export type PostureArea = 'permissions' | 'workloads' | 'exposure' | 'network'

export type PostureSeverity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'

export interface PostureResource {
  kind: string
  namespace: string | null
  name: string
}

export interface PostureFinding {
  /** 16 lowercase hex chars; stable across scans. */
  fingerprint: string
  check: string
  area: PostureArea
  severity: PostureSeverity
  title: string
  resource: PostureResource
  detail: string
  remediation: string
  accepted: boolean
  accepted_reason: string | null
}

export interface PostureReport {
  generated_at: string
  cluster_connected: boolean
  /** Counts exclude accepted findings; `accepted` counts those. */
  summary: {
    critical: number
    high: number
    medium: number
    low: number
    accepted: number
  }
  areas: Record<PostureArea, number>
  findings: PostureFinding[]
}

export type ConnectivityRunStatus = 'running' | 'completed' | 'failed'

export type EnforcementVerdict = 'enforced' | 'not_enforced' | 'inconclusive'

export type ConnectivityResultVerdict = 'ok' | 'leak' | 'blocked_unexpectedly'

export interface ConnectivityResult {
  /** "svc/ns:port" */
  target: string
  namespace: string
  service: string
  port: number
  reachable: boolean
  expected: 'blocked' | 'allowed'
  verdict: ConnectivityResultVerdict
  finding_severity: string | null
}

export interface ConnectivityRun {
  id: number
  status: ConnectivityRunStatus
  started_at: string | null
  finished_at: string | null
  error: string | null
  enforcement: { verdict: EnforcementVerdict; detail: string } | null
  results: ConnectivityResult[]
}

export const getSecurityPosture = async (
  includeSystem = false,
): Promise<PostureReport> => {
  const { data } = await api.get('/api/security-audit/posture', {
    params: { include_system: includeSystem },
  })
  return data
}

/** Marks a finding as an accepted risk (reason: 1–300 chars). */
export const acceptPostureRisk = async (
  fingerprint: string,
  reason: string,
): Promise<void> => {
  await api.post(
    `/api/security-audit/posture/${encodeURIComponent(fingerprint)}/accept`,
    { reason },
  )
}

export const unacceptPostureRisk = async (
  fingerprint: string,
): Promise<void> => {
  await api.delete(
    `/api/security-audit/posture/${encodeURIComponent(fingerprint)}/accept`,
  )
}

/** Starts the connectivity test; rejects with 409 when one is running. */
export const startConnectivityTest = async (): Promise<{ run_id: number }> => {
  const { data } = await api.post('/api/security-audit/connectivity-test')
  return data
}

/** Latest connectivity test run, or null when none has run yet. */
export const getConnectivityTest =
  async (): Promise<ConnectivityRun | null> => {
    try {
      const { data } = await api.get('/api/security-audit/connectivity-test')
      return data ?? null
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 404) return null
      throw err
    }
  }
