import { api } from './client'
import type {
  DatabaseDump,
  DatabaseDumpRestore,
  DumpConfigDiagnosis,
  DumpConfigOverrideRequest,
  DumpMethod,
  DumpTargetSecrets,
  DumpableTarget,
} from '@/types/domain'

export const getDumpableDatabases = async (): Promise<DumpableTarget[]> => {
  const { data } = await api.get('/api/database-dumps/dumpable')
  return data
}

export const getDatabaseDumps = async (
  dbName: string | null = null,
): Promise<DatabaseDump[]> => {
  const { data } = await api.get('/api/database-dumps', {
    params: dbName ? { db_name: dbName } : {},
  })
  return data
}

export const createDatabaseDump = async (
  dbName: string,
  method = 'db',
  targetId: number | null = null,
) => {
  const { data } = await api.post('/api/database-dumps', {
    db_name: dbName,
    method,
    target_id: targetId,
  })
  return data
}

export const deleteDatabaseDump = async (dumpId: number) => {
  const { data } = await api.delete(`/api/database-dumps/${dumpId}`)
  return data
}

export const downloadDatabaseDump = async (
  dumpId: number,
  fileName?: string,
): Promise<void> => {
  const response = await api.get(`/api/database-dumps/${dumpId}/download`, {
    responseType: 'blob',
  })
  const url = window.URL.createObjectURL(new Blob([response.data]))
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', fileName || `dump-${dumpId}`)
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
}

export const importDatabaseDump = async (
  file: File,
  dbName: string,
  method = 'db',
  targetId: number | null = null,
) => {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('db_name', dbName)
  formData.append('method', method)
  if (targetId != null) formData.append('target_id', String(targetId))
  const { data } = await api.post('/api/database-dumps/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export const restoreDatabaseDump = async (
  dumpId: number,
  targetDb: string | null = null,
) => {
  const { data } = await api.post('/api/database-dumps/restore', {
    dump_id: dumpId,
    target_db: targetDb,
  })
  return data
}

export const getDatabaseDumpRestores = async (): Promise<
  DatabaseDumpRestore[]
> => {
  const { data } = await api.get('/api/database-dumps/restores/all')
  return data
}

// --- dump target configuration ----------------------------------------------

/** How a dump for this target resolves, and whether it will work.
 *  Returns 200 even with no cluster connected — check `verdict`/`probe_error`. */
export const diagnoseDumpTarget = async (
  dbName: string,
  method: DumpMethod = 'db',
  opts: { probe?: boolean } = {},
): Promise<DumpConfigDiagnosis> => {
  const { data } = await api.get(
    `/api/database-dumps/config/${encodeURIComponent(dbName)}`,
    { params: { method, ...(opts.probe === false ? { probe: false } : {}) } },
  )
  return data
}

/** Replace the target's locator override. Full replace: omitted fields are
 *  cleared. Resolves to a *fresh* diagnosis reflecting the change. */
export const updateDumpTargetOverride = async (
  dbName: string,
  method: DumpMethod,
  override: DumpConfigOverrideRequest,
): Promise<DumpConfigDiagnosis> => {
  const { data } = await api.put(
    `/api/database-dumps/config/${encodeURIComponent(dbName)}`,
    override,
    { params: { method } },
  )
  return data
}

/** Clear the whole override. To clear one field, PUT without it instead. */
export const clearDumpTargetOverride = async (
  dbName: string,
  method: DumpMethod,
): Promise<DumpConfigDiagnosis> => {
  const { data } = await api.delete(
    `/api/database-dumps/config/${encodeURIComponent(dbName)}`,
    { params: { method } },
  )
  return data
}

/** Admin only. POST (not GET) so the plaintext stays out of proxy logs and
 *  browser history. */
export const revealDumpTargetSecrets = async (
  dbName: string,
  method: DumpMethod = 'db',
): Promise<DumpTargetSecrets> => {
  const { data } = await api.post(
    `/api/database-dumps/config/${encodeURIComponent(dbName)}/reveal`,
    {},
    { params: { method } },
  )
  return data
}
