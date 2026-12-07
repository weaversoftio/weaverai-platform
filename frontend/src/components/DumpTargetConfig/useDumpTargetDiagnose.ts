import { useCallback, useEffect, useRef, useState } from 'react'
import axios from 'axios'
import {
  clearDumpTargetOverride,
  diagnoseDumpTarget,
  revealDumpTargetSecrets,
  updateDumpTargetOverride,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import type {
  DumpConfigDiagnosis,
  DumpConfigOverrideRequest,
  DumpConfigOverrideResponse,
  DumpMethod,
  DumpTargetSecrets,
} from '@/types/domain'

export interface DumpSaveError {
  message: string
  fieldErrors: Record<string, string>
}

/**
 * The override validator answers with `400 { detail: { detail, field_errors } }`
 * — note `detail` is an *object*, so `getErrorMessage` would stringify it to
 * "[object Object]". Read the nested shape, and only fall back when the body
 * isn't the collected-errors envelope (a 403, a proxy 502, a network drop).
 */
export function parseDumpSaveError(
  err: unknown,
  fallback = 'Failed to save the override',
): DumpSaveError {
  if (axios.isAxiosError(err)) {
    const detail = (err.response?.data as { detail?: unknown } | undefined)
      ?.detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const body = detail as { detail?: unknown; field_errors?: unknown }
      const fieldErrors: Record<string, string> = {}
      if (body.field_errors && typeof body.field_errors === 'object') {
        for (const [k, v] of Object.entries(
          body.field_errors as Record<string, unknown>,
        )) {
          fieldErrors[k] = typeof v === 'string' ? v : String(v)
        }
      }
      const message =
        typeof body.detail === 'string' && body.detail
          ? body.detail
          : Object.keys(fieldErrors).length
            ? 'Some values were rejected — see the fields below.'
            : err.message || fallback
      return { message, fieldErrors }
    }
  }
  return { message: getErrorMessage(err, fallback), fieldErrors: {} }
}

/**
 * Turn a stored override back into an editable/PUT-able payload.
 *
 * `PUT` is a full replace, so this is also how a *per-field* reset is built:
 * take the current override and drop the one key. The password can't be read
 * back, so `keep_pg_password` preserves it across an unrelated edit.
 */
export function overrideToRequest(
  ov?: DumpConfigOverrideResponse | null,
): DumpConfigOverrideRequest {
  if (!ov) return {}
  const req: DumpConfigOverrideRequest = {}
  const copy = <K extends keyof DumpConfigOverrideRequest>(k: K) => {
    const v = (ov as unknown as Record<string, unknown>)[k as string]
    if (v !== null && v !== undefined && v !== '') {
      req[k] = v as DumpConfigOverrideRequest[K]
    }
  }
  copy('release_name')
  copy('namespace')
  copy('label_selector')
  copy('container')
  copy('engine')
  copy('sqlite_db_path')
  copy('pg_host')
  copy('pg_port')
  copy('pg_dbname')
  copy('pg_user')
  copy('secret_name')
  copy('notes')
  if (ov.secret_keys && Object.keys(ov.secret_keys).length) {
    req.secret_keys = { ...ov.secret_keys }
  }
  if (ov.pg_password_set) req.keep_pg_password = true
  return req
}

export interface UseDumpTargetDiagnoseOptions {
  /** False short-circuits everything — no request is ever issued. */
  enabled?: boolean
  /** Pass false to get the static half only (no cluster calls). */
  probe?: boolean
}

export interface UseDumpTargetDiagnoseResult {
  data: DumpConfigDiagnosis | null
  loading: boolean
  error: string | null
  refresh: () => Promise<void>
  /** Resolves to the fresh diagnosis, or null when the save was rejected. */
  save: (
    override: DumpConfigOverrideRequest,
  ) => Promise<DumpConfigDiagnosis | null>
  clear: () => Promise<DumpConfigDiagnosis | null>
  reveal: () => Promise<void>
  secrets: DumpTargetSecrets | null
  hideSecrets: () => void
  saving: boolean
  saveError: string | null
  fieldErrors: Record<string, string>
  /** Reveal is admin-gated server-side too; a 403 lands here, not in `error`. */
  revealError: string | null
  revealing: boolean
}

/**
 * Owns every piece of dump-target diagnose state.
 *
 * Deliberately does **not** poll: a diagnosis is a probe of a configuration,
 * not a job status. It refreshes on target change, on an explicit `refresh()`,
 * and because `PUT`/`DELETE` return a fresh diagnosis, on every save.
 */
export function useDumpTargetDiagnose(
  dbName: string,
  method: DumpMethod = 'db',
  opts: UseDumpTargetDiagnoseOptions = {},
): UseDumpTargetDiagnoseResult {
  const { enabled = true, probe = true } = opts

  const [data, setData] = useState<DumpConfigDiagnosis | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [secrets, setSecrets] = useState<DumpTargetSecrets | null>(null)
  const [revealError, setRevealError] = useState<string | null>(null)
  const [revealing, setRevealing] = useState(false)

  // Which write is allowed to land. Bumped by every request start and by the
  // target-change cleanup, so a slow probe for the previous target can never
  // overwrite the current one.
  const genRef = useRef(0)
  // Separate from `genRef`: the spinner should only stop when nothing is left.
  const inflightRef = useRef(0)

  const load = useCallback(async () => {
    if (!enabled) return
    const gen = ++genRef.current
    inflightRef.current += 1
    setLoading(true)
    try {
      const fresh = await diagnoseDumpTarget(dbName, method, { probe })
      if (genRef.current !== gen) return
      setData(fresh)
      setError(null)
    } catch (err) {
      if (genRef.current !== gen) return
      setError(getErrorMessage(err, 'Failed to read the dump configuration'))
    } finally {
      inflightRef.current -= 1
      if (inflightRef.current === 0) setLoading(false)
    }
  }, [dbName, method, probe, enabled])

  useEffect(() => {
    // A new target means the old answer, the old secrets and the old validation
    // errors are all lies. Drop them before the first byte of the new one.
    setData(null)
    setError(null)
    setSecrets(null)
    setRevealError(null)
    setSaveError(null)
    setFieldErrors({})
    if (!enabled) {
      setLoading(false)
      return
    }
    void load()
    return () => {
      genRef.current += 1
    }
  }, [enabled, load])

  const applyWrite = useCallback(
    async (
      run: () => Promise<DumpConfigDiagnosis>,
      fallback: string,
    ): Promise<DumpConfigDiagnosis | null> => {
      setSaving(true)
      setSaveError(null)
      setFieldErrors({})
      try {
        const fresh = await run()
        // The write is newer than any probe still in the air.
        genRef.current += 1
        setData(fresh)
        setError(null)
        // A changed locator can point at a different secret.
        setSecrets(null)
        setRevealError(null)
        return fresh
      } catch (err) {
        const parsed = parseDumpSaveError(err, fallback)
        setSaveError(parsed.message)
        setFieldErrors(parsed.fieldErrors)
        return null
      } finally {
        setSaving(false)
      }
    },
    [],
  )

  const save = useCallback(
    (override: DumpConfigOverrideRequest) =>
      applyWrite(
        () => updateDumpTargetOverride(dbName, method, override),
        'Failed to save the override',
      ),
    [applyWrite, dbName, method],
  )

  const clear = useCallback(
    () =>
      applyWrite(
        () => clearDumpTargetOverride(dbName, method),
        'Failed to clear the override',
      ),
    [applyWrite, dbName, method],
  )

  const reveal = useCallback(async () => {
    setRevealing(true)
    setRevealError(null)
    try {
      const s = await revealDumpTargetSecrets(dbName, method)
      setSecrets(s)
    } catch (err) {
      setRevealError(getErrorMessage(err, 'Could not reveal the credentials'))
    } finally {
      setRevealing(false)
    }
  }, [dbName, method])

  const hideSecrets = useCallback(() => {
    setSecrets(null)
    setRevealError(null)
  }, [])

  return {
    data,
    loading,
    error,
    refresh: load,
    save,
    clear,
    reveal,
    secrets,
    hideSecrets,
    saving,
    saveError,
    fieldErrors,
    revealError,
    revealing,
  }
}

export default useDumpTargetDiagnose
