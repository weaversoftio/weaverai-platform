import { api } from './client'

/**
 * SBOM Security Center (`/api/sbom`, admin-only).
 *
 * One SBOM per product (a registry image, a cluster workload image, or an
 * uploaded CycloneDX/SPDX file). The backend matches every component against
 * OSV.dev and recommends a verified fixed version per vulnerable package.
 */

export type SbomSource = 'registry' | 'cluster' | 'upload' | 'cluster-config'

export type SbomDocumentStatus =
  'pending' | 'generating' | 'analyzing' | 'ready' | 'error'

/** Statuses that mean work is still running in the background. */
export const SBOM_BUSY_STATUSES: readonly SbomDocumentStatus[] = [
  'pending',
  'generating',
  'analyzing',
]

export interface SbomSeverityCounts {
  critical: number
  high: number
  medium: number
  low: number
  unknown: number
}

export interface SbomScannerStatus {
  trivy_available: boolean
  trivy_version: string | null
  trivy_operator_installed: boolean
  registry_host: string
  osv_api_url: string
}

export interface SbomSummary {
  products: number
  components: number
  /** Unique vulnerability ids across all documents. */
  vulnerabilities: SbomSeverityCounts & { total: number }
  fixable: number
  verified_fixes: number
  last_analyzed_at: string | null
  /** Unique leaked-credential fingerprints, excluding ignored ones. */
  secrets: SbomSeverityCounts & { total: number }
}

export interface SbomDocumentSummary {
  id: number
  source: SbomSource
  product: string
  version: string
  image_ref: string | null
  namespaces: string[]
  status: SbomDocumentStatus
  error: string | null
  component_count: number
  counts: SbomSeverityCounts
  fixable_count: number
  created_at: string
  analyzed_at: string | null
  /** Leaked credentials in this product, excluding ignored ones. */
  secret_count: number
  /** null = never scanned for secrets. */
  secrets_status: 'ready' | 'error' | string | null
  secrets_scanned_at: string | null
}

export interface SbomComponent {
  name: string
  version: string | null
  purl: string | null
  ecosystem: string | null
  type: string | null
  licenses: string[]
}

export interface SbomFix {
  fix_available: boolean
  /** Smallest version that fixes every known vuln (from OSV ranges). */
  required_version: string | null
  /** First published version >= required with zero known vulns. */
  recommended_version: string | null
  /** True when recommended_version was checked: published and clean on OSV. */
  verified: boolean
  latest_version: string | null
  latest_clean: boolean | null
  same_major: boolean | null
  verification_note: string | null
}

/** Severity as reported by the backend (e.g. `CRITICAL`, `HIGH`). */
export type SbomSeverity = string

interface SbomFindingBase {
  id: string
  aliases: string[]
  severity: SbomSeverity
  summary: string | null
  url: string | null
  ecosystem: string | null
  package: string
  fix: SbomFix
}

export interface SbomFinding extends SbomFindingBase {
  installed_version: string
}

export interface SbomVulnerabilityProduct {
  id: number
  product: string
  version: string
}

export interface SbomVulnerabilityRow extends SbomFindingBase {
  installed_versions: string[]
  products: SbomVulnerabilityProduct[]
}

export interface SbomDocumentDetail extends SbomDocumentSummary {
  components: SbomComponent[]
  findings: SbomFinding[]
}

export interface SbomRegistryImage {
  repository: string
  tags: string[]
  ref_latest: string
}

export interface SbomRegistryImages {
  registry_host: string
  images: SbomRegistryImage[]
  error?: string | null
}

export interface SbomVulnerabilityFilters {
  severity?: string
  product_id?: number
  q?: string
}

export const getSbomStatus = async (): Promise<SbomScannerStatus> => {
  const { data } = await api.get('/api/sbom/status')
  return data
}

export const getSbomSummary = async (): Promise<SbomSummary> => {
  const { data } = await api.get('/api/sbom/summary')
  return data
}

export const listSbomDocuments = async (): Promise<SbomDocumentSummary[]> => {
  const { data } = await api.get('/api/sbom/documents')
  return Array.isArray(data) ? data : []
}

export const getSbomDocument = async (
  id: number,
): Promise<SbomDocumentDetail> => {
  const { data } = await api.get(`/api/sbom/documents/${id}`)
  return data
}

/** Pick the filename out of a Content-Disposition header, if present. */
export const filenameFromDisposition = (
  header: string | null | undefined,
): string | null => {
  if (!header) return null
  const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(header)
  if (star) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''))
    } catch {
      /* fall through to the plain filename */
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  return plain ? plain[1].trim() : null
}

/**
 * Download the raw SBOM file. Goes through the authenticated axios client
 * (Bearer token), so a plain <a href> would not work here.
 */
export const exportSbomDocument = async (
  id: number,
  fallbackName = `sbom-${id}.json`,
): Promise<void> => {
  const response = await api.get(`/api/sbom/documents/${id}/export`, {
    responseType: 'blob',
  })
  const headers = (response.headers ?? {}) as Record<string, string | undefined>
  const name =
    filenameFromDisposition(headers['content-disposition']) || fallbackName
  const blob =
    response.data instanceof Blob
      ? response.data
      : new Blob([response.data], { type: 'application/json' })
  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', name)
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
}

export const deleteSbomDocument = async (id: number): Promise<void> => {
  await api.delete(`/api/sbom/documents/${id}`)
}

export const reanalyzeSbomDocument = async (
  id: number,
): Promise<SbomDocumentSummary> => {
  const { data } = await api.post(`/api/sbom/documents/${id}/analyze`)
  return data
}

/** Full vulnerability scan (scheduled every `interval_hours`, or Run now). */
export interface SbomScanState {
  status: 'idle' | 'running' | string
  trigger: 'scheduled' | 'manual' | string | null
  started_at: string | null
  finished_at: string | null
  next_run_at: string | null
  last_result: 'completed' | 'failed' | string | null
  interval_hours: number
  schedule_enabled: boolean
  documents_total: number
  documents_done: number
  documents_failed: number
  /** (advisory, package) pairs found that the previous scan didn't have. */
  new_vulnerabilities: number
  /** Leaked-credential fingerprints the previous scan didn't have. */
  new_secrets: number
  /** New Kubernetes permission/isolation findings since the previous scan. */
  new_k8s_findings?: number
  error: string | null
}

export const getSbomScanState = async (): Promise<SbomScanState> => {
  const { data } = await api.get('/api/sbom/scan')
  return data
}

/** Starts a full scan now; rejects with 409 when one is already running. */
export const runSbomScanNow = async (): Promise<SbomScanState> => {
  const { data } = await api.post('/api/sbom/scan')
  return data
}

export const analyzeAllSbomDocuments = async (): Promise<{
  queued: number
}> => {
  const { data } = await api.post('/api/sbom/analyze-all')
  return data
}

export const uploadSbom = async (
  file: File,
  product: string,
  version?: string,
): Promise<SbomDocumentSummary> => {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('product', product)
  if (version) formData.append('version', version)
  const { data } = await api.post('/api/sbom/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export const listSbomRegistryImages = async (): Promise<SbomRegistryImages> => {
  const { data } = await api.get('/api/sbom/registry/images')
  return {
    registry_host: data?.registry_host ?? '',
    images: data?.images ?? [],
    error: data?.error ?? null,
  }
}

/** Queue SBOM generation for full image refs (max 50 per call). */
export const scanSbomRegistryImages = async (
  images: string[],
): Promise<SbomDocumentSummary[]> => {
  const { data } = await api.post('/api/sbom/registry/scan', { images })
  return data?.queued ?? []
}

/** Import trivy-operator SbomReports. 409 when trivy-operator is missing. */
export const importClusterSboms = async (): Promise<SbomDocumentSummary[]> => {
  const { data } = await api.post('/api/sbom/cluster/import')
  return data?.queued ?? []
}

/** One advisory inside a fix row. */
export interface SbomFixIssue {
  id: string
  aliases: string[]
  /** CRITICAL | HIGH | MEDIUM | LOW | UNKNOWN */
  severity: SbomSeverity
  summary: string | null
  url: string | null
}

export type SbomFixAction = 'upgrade' | 'upgrade_unverified' | 'no_fix'

/** One vulnerable package (per installed version) and what to upgrade it to. */
export interface SbomFixRow {
  ecosystem: string
  package: string
  installed_version: string
  worst_severity: SbomSeverity
  counts: SbomSeverityCounts
  issue_count: number
  /** Issues the recommended version still doesn't fix (no fix published). */
  unfixed_count: number
  action: SbomFixAction
  fix: SbomFix
  issues: SbomFixIssue[]
  products: SbomVulnerabilityProduct[]
}

/** Fix to-do list, already sorted worst first. */
export const listSbomFixes = async (
  productId?: number,
): Promise<SbomFixRow[]> => {
  const params: Record<string, number> = {}
  if (productId != null) params.product_id = productId
  const { data } = await api.get('/api/sbom/fixes', { params })
  return Array.isArray(data) ? data : []
}

/**
 * Aggregated vulnerability rows. Severity is deliberately not sent by the UI
 * (it filters client-side), but the param is supported for other callers.
 */
export const listSbomVulnerabilities = async (
  filters: SbomVulnerabilityFilters = {},
): Promise<SbomVulnerabilityRow[]> => {
  const params: Record<string, string | number> = {}
  if (filters.severity) params.severity = filters.severity
  if (filters.product_id != null) params.product_id = filters.product_id
  const q = filters.q?.trim()
  if (q) params.q = q
  const { data } = await api.get('/api/sbom/vulnerabilities', { params })
  return Array.isArray(data) ? data : []
}

// ---------------------------------------------------------------------------
// Leaked credentials
// ---------------------------------------------------------------------------

export type SecretSourceKind = 'image' | 'cluster-config' | 'report'

/**
 * One leaked-credential finding. The raw value is never sent by the backend;
 * `masked` (e.g. `AKIA********`) is the only value that may be displayed.
 */
export interface SecretFinding {
  /** Stable across scans, so ignores persist. */
  fingerprint: string
  rule_id: string
  /** e.g. "AWS Access Key". */
  title: string
  category: string
  /** CRITICAL | HIGH | MEDIUM | LOW | UNKNOWN */
  severity: SbomSeverity
  location: string
  file?: string | null
  line?: number | null
  masked: string
  source_kind: SecretSourceKind | string
  layer?: string | null
  commit?: string | null
  remediation: string
}

export interface SecretProduct extends SbomVulnerabilityProduct {
  source: SbomSource | string
}

export interface SecretRow extends SecretFinding {
  products: SecretProduct[]
  ignored: boolean
  ignored_reason?: string | null
}

export interface SecretFilters {
  productId?: number
  q?: string
  includeIgnored?: boolean
}

/** One row per fingerprint, sorted by severity desc, then title. */
export const listSbomSecrets = async (
  filters: SecretFilters = {},
): Promise<SecretRow[]> => {
  const params: Record<string, string | number | boolean> = {}
  if (filters.productId != null) params.product_id = filters.productId
  const q = filters.q?.trim()
  if (q) params.q = q
  if (filters.includeIgnored) params.include_ignored = true
  const { data } = await api.get('/api/sbom/secrets', { params })
  return Array.isArray(data) ? data : []
}

/** `reason` must be 1–300 characters. */
export const ignoreSbomSecret = async (
  fingerprint: string,
  reason: string,
): Promise<void> => {
  await api.post(
    `/api/sbom/secrets/${encodeURIComponent(fingerprint)}/ignore`,
    { reason },
  )
}

export const unignoreSbomSecret = async (
  fingerprint: string,
): Promise<void> => {
  await api.delete(
    `/api/sbom/secrets/${encodeURIComponent(fingerprint)}/ignore`,
  )
}

/** Upload a Trivy or Gitleaks secret-scan JSON report (max 20 MB). */
export const uploadSecretReport = async (
  file: File,
  product: string,
  version?: string,
): Promise<SbomDocumentSummary> => {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('product', product)
  if (version) formData.append('version', version)
  const { data } = await api.post('/api/sbom/secrets/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

/** Scan pod env values and ConfigMaps now. 409 when no cluster is connected. */
export const scanClusterConfig = async (): Promise<SbomDocumentSummary[]> => {
  const { data } = await api.post('/api/sbom/cluster/config-scan')
  return data?.queued ?? []
}
