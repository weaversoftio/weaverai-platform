import { api } from './client'
import type { ModelImportOperation } from '@/types/domain'
import { notifyOperationsChanged } from '@/utils/adaptivePoll'

export interface ModelUploadTarget {
  id: number
  name: string
  type: string
  is_default: boolean
}

export interface ModelUploadCapabilities {
  s3_ready: boolean
  s3_reason: string
  targets: ModelUploadTarget[]
  direct_archive_enabled?: boolean
  direct_archive_max_bytes?: number
  ephemeral_s3_configured?: boolean
  ephemeral_s3_reason?: string
}

export interface PresignedPart {
  part_number: number
  url: string
}

export interface ModelUploadPresignRequest {
  filename: string
  size_bytes: number
  target_id?: number
  destination?: 'gallery'
  gallery_model_name?: string
  target_node?: string
}

export interface ModelUploadPresignResponse {
  mode: 'single' | 'multipart'
  bucket: string
  object_key: string
  target_id?: number
  operation_id?: number
  url?: string
  upload_id?: string
  part_size_bytes?: number
  parts?: PresignedPart[]
  expires_in_seconds: number
}

export interface CompletedPart {
  part_number: number
  etag: string
}

export interface ModelUploadCompleteMultipartRequest {
  bucket: string
  object_key: string
  upload_id: string
  target_id?: number
  destination?: 'gallery'
  parts: CompletedPart[]
}

export interface ModelUploadAbortMultipartRequest {
  bucket: string
  object_key: string
  upload_id: string
  target_id?: number
  destination?: 'gallery'
}

export interface ModelImportRequest {
  bucket: string
  object_key: string
  target_id?: number
  name: string
  namespace?: string
  destination_kind: 'pvc' | 'hostpath' | 'gallery'
  storage_size?: string
  storage_class_name?: string
  target_node?: string
  delete_source_after_import?: boolean
  chown_uid?: number
  chown_gid?: number
  operation_id?: number
}

export interface ModelImportResponse {
  success: boolean
  message: string
  job_name: string
  destination_path: string
  pvc_name?: string
  operation_id?: number
  status?: string
  model_name?: string
}

export const getModelUploadCapabilities =
  async (): Promise<ModelUploadCapabilities> => {
    const { data } = await api.get('/api/model-uploads/capabilities')
    return data
  }

export const presignModelUpload = async (
  payload: ModelUploadPresignRequest,
): Promise<ModelUploadPresignResponse> => {
  const { data } = await api.post('/api/model-uploads/presign', payload)
  notifyOperationsChanged()
  return data
}

export const completeMultipartUpload = async (
  payload: ModelUploadCompleteMultipartRequest,
) => {
  const { data } = await api.post(
    '/api/model-uploads/complete-multipart',
    payload,
  )
  return data
}

export const abortMultipartUpload = async (
  payload: ModelUploadAbortMultipartRequest,
) => {
  const { data } = await api.post('/api/model-uploads/abort-multipart', payload)
  return data
}

export const startModelImport = async (
  payload: ModelImportRequest,
): Promise<ModelImportResponse> => {
  const { data } = await api.post('/api/model-uploads/import', payload)
  notifyOperationsChanged()
  return data
}

export const importGalleryArchive = async (
  file: File,
  payload: { name: string; target_node: string; namespace?: string },
  onProgress?: (progress: { loaded: number; total: number; pct: number }) => void,
): Promise<ModelImportResponse> => {
  const form = new FormData()
  form.append('file', file)
  form.append('name', payload.name)
  form.append('target_node', payload.target_node)
  form.append('namespace', payload.namespace ?? 'inference')
  const totalBytes = file.size
  // The server creates the operation when this request begins; poll fast now.
  notifyOperationsChanged()
  const { data } = await api.post('/api/model-uploads/import-archive', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    // Body receive can take hours for large archives; extract no longer blocks.
    timeout: 0,
    validateStatus: (status) =>
      (status >= 200 && status < 300) || status === 202,
    onUploadProgress: (event) => {
      if (!onProgress) return
      const total = event.total || totalBytes
      const loaded = event.loaded
      const pct =
        total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0
      onProgress({ loaded, total, pct })
    },
  })
  return data
}

export const getModelUploadOperations = async (): Promise<{
  operations: ModelImportOperation[]
}> => {
  const { data } = await api.get('/api/model-uploads/operations')
  return data
}

export const getModelUploadOperationHistory = async (): Promise<{
  operations: ModelImportOperation[]
}> => {
  const { data } = await api.get('/api/model-uploads/operations/history')
  return data
}

export const cancelModelUploadOperation = async (id: number) => {
  const { data } = await api.post(`/api/model-uploads/operations/${id}/cancel`)
  notifyOperationsChanged()
  return data as ModelImportOperation
}

export const reportModelUploadOperationProgress = async (
  id: number,
  progressPercent: number,
) => {
  const { data } = await api.post(`/api/model-uploads/operations/${id}/progress`, {
    progress_percent: Math.max(0, Math.min(100, Math.round(progressPercent))),
  })
  return data as ModelImportOperation
}

/**
 * Throttled reporter for browser→S3 upload progress (best-effort; failures ignored).
 * Sends when percent jumps by ≥2, every ~2s, or on 100%.
 */
export function createOperationProgressReporter(
  operationId: number | null | undefined,
): { report: (pct: number) => void; flush: (pct: number) => Promise<void> } {
  if (operationId == null) {
    return { report: () => undefined, flush: async () => undefined }
  }
  let lastSent = -1
  let lastAt = 0
  let pending: number | null = null
  let timer: ReturnType<typeof setTimeout> | null = null

  const send = async (pct: number) => {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)))
    if (clamped === lastSent) return
    lastSent = clamped
    lastAt = Date.now()
    try {
      await reportModelUploadOperationProgress(operationId, clamped)
    } catch {
      // Gallery imports is best-effort; local UI progress still works.
    }
  }

  const report = (pct: number) => {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)))
    const now = Date.now()
    if (
      clamped === 100 ||
      lastSent < 0 ||
      clamped - lastSent >= 2 ||
      now - lastAt >= 2000
    ) {
      if (timer) {
        clearTimeout(timer)
        timer = null
      }
      pending = null
      void send(clamped)
      return
    }
    pending = clamped
    if (!timer) {
      timer = setTimeout(() => {
        timer = null
        if (pending != null) {
          void send(pending)
          pending = null
        }
      }, 2000)
    }
  }

  return { report, flush: send }
}

export const retryModelUploadOperation = async (id: number) => {
  const { data } = await api.post(`/api/model-uploads/operations/${id}/retry`)
  notifyOperationsChanged()
  return data as {
    needs_reupload: boolean
    target_node: string
    gallery_model_name: string
    operation_id: number
  }
}

export const dismissModelUploadOperation = async (id: number) => {
  const { data } = await api.post(`/api/model-uploads/operations/${id}/dismiss`)
  return data as ModelImportOperation
}

export const clearModelUploadOperationHistory = async () => {
  const { data } = await api.delete('/api/model-uploads/operations/history')
  return data as { success: boolean; message: string }
}

export const getModelUploadJobs = async (namespace = 'inference') => {
  const { data } = await api.get('/api/model-uploads/jobs', {
    params: { namespace },
  })
  return data
}

export const getModelUploadJobLogs = async (
  jobName: string,
  namespace = 'inference',
  tailLines = 500,
) => {
  const { data } = await api.get(
    `/api/model-uploads/jobs/${encodeURIComponent(jobName)}/logs`,
    { params: { namespace, tail_lines: tailLines } },
  )
  return data
}

export const stopModelUploadJob = async (
  jobName: string,
  namespace = 'inference',
) => {
  const { data } = await api.post(
    `/api/model-uploads/jobs/${encodeURIComponent(jobName)}/stop`,
    null,
    { params: { namespace } },
  )
  return data
}

export const deleteModelUploadJob = async (
  jobName: string,
  namespace = 'inference',
) => {
  const { data } = await api.delete(
    `/api/model-uploads/jobs/${encodeURIComponent(jobName)}`,
    { params: { namespace } },
  )
  return data
}

export const deleteModelUploadPvc = async (
  pvcName: string,
  namespace = 'inference',
) => {
  const { data } = await api.delete(
    `/api/model-uploads/pvcs/${encodeURIComponent(pvcName)}`,
    { params: { namespace } },
  )
  return data
}

/**
 * Raw PUT of the whole file to a presigned S3 URL.
 *
 * Deliberately bypasses the shared `api` axios instance: this request goes to
 * a different origin (the Garage S3 gateway) with auth baked into the signed
 * query string, so it must carry neither this app's Bearer token nor its
 * relative `/api/...` baseURL.
 */
export function uploadToS3(
  url: string,
  file: File,
  onProgress: (pct: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', url, true)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress(Math.round((event.loaded / event.total) * 100))
      }
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(100)
        resolve()
      } else {
        reject(
          new Error(
            `Upload failed with status ${xhr.status}: ${xhr.statusText || 'unknown error'}`,
          ),
        )
      }
    }
    xhr.onerror = () => reject(new Error('Upload failed: network error'))
    xhr.onabort = () => reject(new Error('Upload aborted'))
    xhr.send(file)
  })
}

/** Uploads a single multipart-upload part and resolves with its ETag (unquoted). */
function uploadPart(url: string, blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', url, true)
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        const etag = (xhr.getResponseHeader('ETag') || '').replace(/^"|"$/g, '')
        if (!etag) {
          reject(new Error('Upload succeeded but no ETag header was returned'))
          return
        }
        resolve(etag)
      } else {
        reject(
          new Error(
            `Part upload failed with status ${xhr.status}: ${xhr.statusText || 'unknown error'}`,
          ),
        )
      }
    }
    xhr.onerror = () => reject(new Error('Part upload failed: network error'))
    xhr.onabort = () => reject(new Error('Part upload aborted'))
    xhr.send(blob)
  })
}

/**
 * Uploads all multipart parts (sliced from `file`) with limited concurrency,
 * aggregating byte-weighted progress across all parts. Returns the
 * `{part_number, etag}` list in part order, ready for `complete-multipart`.
 */
export async function uploadPartsMultipart(
  parts: PresignedPart[],
  file: File,
  partSizeBytes: number,
  onProgress: (pct: number) => void,
): Promise<CompletedPart[]> {
  const totalBytes = file.size
  const uploadedBytesByPart = new Array(parts.length).fill(0)

  const reportProgress = () => {
    const uploaded = uploadedBytesByPart.reduce((sum, n) => sum + n, 0)
    const pct = totalBytes > 0 ? Math.round((uploaded / totalBytes) * 100) : 0
    onProgress(Math.min(99, pct))
  }

  const results: CompletedPart[] = new Array(parts.length)
  const CONCURRENCY = 3
  let nextIndex = 0

  const runNext = async (): Promise<void> => {
    const index = nextIndex
    nextIndex += 1
    if (index >= parts.length) return
    const part = parts[index]
    const offset = index * partSizeBytes
    const blob = file.slice(offset, Math.min(offset + partSizeBytes, file.size))
    const etag = await uploadPart(part.url, blob)
    uploadedBytesByPart[index] = blob.size
    reportProgress()
    results[index] = { part_number: part.part_number, etag }
    await runNext()
  }

  const workers = Array.from(
    { length: Math.min(CONCURRENCY, parts.length) },
    () => runNext(),
  )
  await Promise.all(workers)
  onProgress(100)
  return results
}
