import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import type {
  DumpConfigDiagnosis,
  DumpConfigField,
  DumpConfigOverrideRequest,
  DumpOverrideField,
} from '@/types/domain'
import { overrideToRequest } from './useDumpTargetDiagnose'

/** Text-editable keys. `secret_keys`, `pg_password` and the flags are special. */
type TextKey = Extract<
  DumpOverrideField,
  | 'release_name'
  | 'namespace'
  | 'label_selector'
  | 'container'
  | 'engine'
  | 'sqlite_db_path'
  | 'pg_host'
  | 'pg_port'
  | 'pg_dbname'
  | 'pg_user'
  | 'secret_name'
  | 'notes'
>

interface FieldSpec {
  key: TextKey
  label: string
  /** The value that applies when the box is left empty. */
  placeholder: string
  hint?: string
  wide?: boolean
  mono?: boolean
  kind?: 'text' | 'select'
  options?: string[]
}

const SELECTOR_RE = /^[^=,\s]+=[^=,]*(,[^=,\s]+=[^=,]*)*$/

/** `default_value` is what applies once the override is gone; else the value. */
function inherited(f?: DumpConfigField | null): string {
  return f?.default_value ?? f?.value ?? ''
}

function sourceHint(f?: DumpConfigField | null): string | undefined {
  if (!f) return undefined
  if (f.detail) return `Inherits: ${f.detail}`
  switch (f.source) {
    case 'install-variables':
      return 'Inherits from an install variable'
    case 'component-row':
      return 'Inherits from the installed component'
    case 'live-probe':
      return 'Inherits what was read from the cluster'
    case 'override':
      return undefined
    default:
      return 'Inherits the built-in default'
  }
}

function parseSecretKeys(raw: string): Record<string, string> | null {
  const out: Record<string, string> = {}
  for (const part of raw.split(',')) {
    const t = part.trim()
    if (!t) continue
    const eq = t.indexOf('=')
    if (eq <= 0) return null
    out[t.slice(0, eq).trim()] = t.slice(eq + 1).trim()
  }
  return out
}

function formatSecretKeys(map?: Record<string, string> | null): string {
  if (!map) return ''
  return Object.entries(map)
    .map(([k, v]) => `${k}=${v}`)
    .join(', ')
}

function sameRequest(
  a: DumpConfigOverrideRequest,
  b: DumpConfigOverrideRequest,
): boolean {
  const norm = (o: DumpConfigOverrideRequest) =>
    JSON.stringify(
      Object.keys(o)
        .filter((k) => {
          const v = (o as Record<string, unknown>)[k]
          return v !== undefined && v !== null && v !== ''
        })
        .sort()
        .map((k) => [k, (o as Record<string, unknown>)[k]]),
    )
  return norm(a) === norm(b)
}

export interface DumpTargetOverrideFormProps {
  id?: string
  data: DumpConfigDiagnosis
  /** Starting draft. Re-seeded whenever `seedKey` changes. */
  seed: DumpConfigOverrideRequest
  seedKey: number
  /** Which input to focus after a (re-)seed. */
  focusField?: TextKey | null
  saving: boolean
  saveError: string | null
  fieldErrors: Record<string, string>
  onSave: (override: DumpConfigOverrideRequest) => void
  onCancel: () => void
  onResetAll: () => void
}

/**
 * The inline edit region.
 *
 * Not a modal, and not a `<details>`: `Use this release` has to open it
 * programmatically and put the caret in the release box, and the whole point is
 * editing *against* the diagnosis you're reading — a modal would cover it.
 *
 * Placeholders show the inherited value, so an empty box means "inherit" and
 * the default stays legible while you type over it.
 */
export default function DumpTargetOverrideForm({
  id,
  data,
  seed,
  seedKey,
  focusField,
  saving,
  saveError,
  fieldErrors,
  onSave,
  onCancel,
  onResetAll,
}: DumpTargetOverrideFormProps): JSX.Element {
  const confirm = useConfirm()
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [secretKeysRaw, setSecretKeysRaw] = useState('')
  const [password, setPassword] = useState('')
  const [pwTouched, setPwTouched] = useState(false)
  const [clearPassword, setClearPassword] = useState(false)
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({})
  const inputs = useRef<Record<string, HTMLElement | null>>({})

  // Re-seed on every open / `Use this release`, never on unrelated re-renders:
  // a rejected save must keep the draft the user is fixing.
  useEffect(() => {
    const next: Record<string, string> = {}
    for (const [k, v] of Object.entries(seed)) {
      if (k === 'secret_keys' || k === 'keep_pg_password') continue
      if (v !== null && v !== undefined) next[k] = String(v)
    }
    setDraft(next)
    setSecretKeysRaw(formatSecretKeys(seed.secret_keys))
    setPassword('')
    setPwTouched(false)
    setClearPassword(false)
    setLocalErrors({})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seedKey])

  useEffect(() => {
    if (!focusField) return
    const el = inputs.current[focusField]
    if (el) {
      el.focus()
      if (el instanceof HTMLInputElement) el.select()
    }
  }, [focusField, seedKey])

  const pg = data.postgres
  const engineEditable =
    !!data.override?.engine ||
    /database_url|database_env|sqlite|detect/i.test(data.engine_source || '')

  const groups = useMemo<Array<[string, FieldSpec[]]>>(() => {
    const target: FieldSpec[] = []
    if (engineEditable) {
      target.push({
        key: 'engine',
        label: 'Engine',
        placeholder: data.engine || '',
        kind: 'select',
        options: ['sqlite', 'postgres'],
        hint: `Detected: ${data.engine_source || 'default'}`,
      })
    }

    const location: FieldSpec[] = [
      {
        key: 'namespace',
        label: 'Namespace',
        placeholder: inherited(data.namespace),
        hint: sourceHint(data.namespace),
        mono: true,
      },
      {
        key: 'release_name',
        label: 'Helm release',
        placeholder: inherited(data.release_name),
        hint:
          sourceHint(data.release_name) ??
          'Also templates the secret name for some drivers',
        mono: true,
      },
      {
        key: 'label_selector',
        label: 'Label selector',
        placeholder: inherited(data.label_selector),
        hint: 'key=value pairs, comma separated. This is what picks the pod.',
        wide: true,
        mono: true,
      },
      {
        key: 'container',
        label: 'Container',
        placeholder: inherited(data.container) || '(pod default)',
        hint: sourceHint(data.container),
        mono: true,
      },
    ]

    const dataGroup: FieldSpec[] = []
    if (data.sqlite_db_path || (!pg && data.engine === 'sqlite')) {
      dataGroup.push({
        key: 'sqlite_db_path',
        label: 'SQLite file',
        placeholder: inherited(data.sqlite_db_path),
        hint: 'Absolute path inside the container',
        wide: true,
        mono: true,
      })
    }
    if (pg) {
      dataGroup.push(
        {
          key: 'pg_host',
          label: 'Host',
          placeholder: inherited(pg.host),
          mono: true,
        },
        {
          key: 'pg_port',
          label: 'Port',
          placeholder: inherited(pg.port),
          mono: true,
        },
        {
          key: 'pg_dbname',
          label: 'Database',
          placeholder: inherited(pg.dbname),
          mono: true,
        },
        {
          key: 'pg_user',
          label: 'User',
          placeholder: inherited(pg.user),
          mono: true,
        },
      )
    }

    const creds: FieldSpec[] = [
      {
        key: 'secret_name',
        label: 'Secret name',
        placeholder: data.credentials?.secret_name || '',
        hint: 'Kubernetes secret the credentials are read from',
        mono: true,
      },
    ]

    return [
      ['Target', target],
      ['Location in cluster', location],
      ['Data', dataGroup],
      ['Credentials', creds],
    ]
  }, [data, pg, engineEditable])

  const build = (): DumpConfigOverrideRequest => {
    const req: DumpConfigOverrideRequest = {}
    for (const [, group] of groups) {
      for (const spec of group) {
        const v = (draft[spec.key] ?? '').trim()
        if (v) req[spec.key] = v
      }
    }
    const notes = (draft.notes ?? '').trim()
    if (notes) req.notes = notes
    const keys = parseSecretKeys(secretKeysRaw)
    if (keys && Object.keys(keys).length) req.secret_keys = keys
    if (pwTouched && password) req.pg_password = password
    else if (data.override?.pg_password_set && !clearPassword) {
      req.keep_pg_password = true
    }
    return req
  }

  const current = build()
  const dirty = !sameRequest(current, overrideToRequest(data.override))

  const validate = (): Record<string, string> => {
    const errs: Record<string, string> = {}
    const sel = (draft.label_selector ?? '').trim()
    if (sel && !SELECTOR_RE.test(sel)) {
      errs.label_selector =
        'Use key=value pairs separated by commas, e.g. app.kubernetes.io/instance=my-release'
    }
    const port = (draft.pg_port ?? '').trim()
    if (port && !/^\d+$/.test(port)) errs.pg_port = 'Must be a number'
    else if (port && (Number(port) < 1 || Number(port) > 65535)) {
      errs.pg_port = 'Must be between 1 and 65535'
    }
    const path = (draft.sqlite_db_path ?? '').trim()
    if (path && !path.startsWith('/')) {
      errs.sqlite_db_path = 'Must be an absolute path'
    }
    if (secretKeysRaw.trim() && !parseSecretKeys(secretKeysRaw)) {
      errs.secret_keys = 'Use name=SECRET_KEY pairs separated by commas'
    }
    return errs
  }

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    const errs = validate()
    setLocalErrors(errs)
    if (Object.keys(errs).length) return
    onSave(build())
  }

  const handleCancel = async () => {
    if (dirty) {
      const ok = await confirm({
        title: 'Discard these changes?',
        message: 'Your edits to the dump target have not been saved.',
        confirmLabel: 'Discard',
      })
      if (!ok) return
    }
    onCancel()
  }

  const errFor = (key: string) => localErrors[key] || fieldErrors[key]

  const renderField = (spec: FieldSpec) => {
    const err = errFor(spec.key)
    const value = draft[spec.key] ?? ''
    const errId = err ? `${id || 'dtc'}-${spec.key}-err` : undefined
    return (
      <div
        key={spec.key}
        className={`dtc-edit-field${spec.wide ? ' dtc-edit-field--wide' : ''}`}
      >
        <label
          className="dtc-edit-label"
          htmlFor={`${id || 'dtc'}-${spec.key}`}
        >
          {spec.label}
        </label>
        {spec.kind === 'select' ? (
          <select
            id={`${id || 'dtc'}-${spec.key}`}
            className={`bk-input dtc-edit-input${err ? ' dtc-edit-input--bad' : ''}`}
            value={value}
            ref={(el) => {
              inputs.current[spec.key] = el
            }}
            aria-invalid={!!err}
            aria-describedby={errId}
            onChange={(e) =>
              setDraft((d) => ({ ...d, [spec.key]: e.target.value }))
            }
          >
            <option value="">
              {spec.placeholder
                ? `Inherit (${spec.placeholder})`
                : 'Inherit the default'}
            </option>
            {(spec.options || []).map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
        ) : (
          <input
            id={`${id || 'dtc'}-${spec.key}`}
            className={`bk-input dtc-edit-input${spec.mono ? ' dtc-edit-input--mono' : ''}${
              err ? ' dtc-edit-input--bad' : ''
            }`}
            value={value}
            placeholder={spec.placeholder}
            aria-invalid={!!err}
            aria-describedby={errId}
            ref={(el) => {
              inputs.current[spec.key] = el
            }}
            onChange={(e) =>
              setDraft((d) => ({ ...d, [spec.key]: e.target.value }))
            }
          />
        )}
        {err ? (
          <span className="dtc-edit-error" id={errId}>
            {err}
          </span>
        ) : (
          spec.hint && <span className="dtc-edit-hint">{spec.hint}</span>
        )}
      </div>
    )
  }

  return (
    <form id={id} className="dtc-edit" onSubmit={handleSubmit}>
      <h4 className="dtc-edit-title">
        Where the platform looks for this database
      </h4>
      <p className="dtc-edit-note">
        This only changes how WeaverAI locates the dump and restore target. It
        does not change the app&apos;s own configuration and does not trigger a
        Helm upgrade — for that, use Edit Config. Leave a box empty to inherit
        the value shown in it.
      </p>

      {saveError && (
        <div className="error-message dtc-edit-banner" role="alert">
          {saveError}
        </div>
      )}

      {groups.map(([name, group]) =>
        group.length ? (
          <fieldset key={name} className="dtc-edit-group">
            <legend className="dtc-group-title">{name}</legend>
            <div className="dtc-edit-grid">{group.map(renderField)}</div>
          </fieldset>
        ) : null,
      )}

      <fieldset className="dtc-edit-group">
        <legend className="dtc-group-title">Credential lookup</legend>
        <div className="dtc-edit-grid">
          <div className="dtc-edit-field dtc-edit-field--wide">
            <label className="dtc-edit-label" htmlFor={`${id || 'dtc'}-skeys`}>
              Secret keys
            </label>
            <input
              id={`${id || 'dtc'}-skeys`}
              className={`bk-input dtc-edit-input dtc-edit-input--mono${
                errFor('secret_keys') ? ' dtc-edit-input--bad' : ''
              }`}
              value={secretKeysRaw}
              placeholder="user=POSTGRES_USER, password=POSTGRES_PASSWORD"
              aria-invalid={!!errFor('secret_keys')}
              onChange={(e) => setSecretKeysRaw(e.target.value)}
            />
            {errFor('secret_keys') ? (
              <span className="dtc-edit-error">{errFor('secret_keys')}</span>
            ) : (
              <span className="dtc-edit-hint">
                Maps a credential name to the key inside the secret. Comma
                separated.
              </span>
            )}
          </div>

          {pg && (
            <div className="dtc-edit-field">
              <label className="dtc-edit-label" htmlFor={`${id || 'dtc'}-pgpw`}>
                Password
              </label>
              <input
                id={`${id || 'dtc'}-pgpw`}
                type="password"
                autoComplete="new-password"
                className={`bk-input dtc-edit-input${
                  errFor('pg_password') ? ' dtc-edit-input--bad' : ''
                }`}
                value={password}
                placeholder={
                  data.override?.pg_password_set
                    ? '•••••••• stored — leave blank to keep'
                    : 'Inherit from the secret'
                }
                aria-invalid={!!errFor('pg_password')}
                onChange={(e) => {
                  setPwTouched(true)
                  setClearPassword(false)
                  setPassword(e.target.value)
                }}
              />
              {errFor('pg_password') ? (
                <span className="dtc-edit-error">{errFor('pg_password')}</span>
              ) : data.override?.pg_password_set && !clearPassword ? (
                <button
                  type="button"
                  className="btn-link dtc-edit-clearpw"
                  onClick={() => {
                    setClearPassword(true)
                    setPwTouched(false)
                    setPassword('')
                  }}
                >
                  Clear the stored password
                </button>
              ) : (
                <span className="dtc-edit-hint">
                  Stored encrypted. Prefer a secret name + keys where possible.
                </span>
              )}
            </div>
          )}
        </div>
      </fieldset>

      <div className="dtc-edit-field dtc-edit-field--wide">
        <label className="dtc-edit-label" htmlFor={`${id || 'dtc'}-notes`}>
          Note (optional)
        </label>
        <input
          id={`${id || 'dtc'}-notes`}
          className="bk-input dtc-edit-input"
          value={draft.notes ?? ''}
          placeholder="Why this override exists"
          onChange={(e) => setDraft((d) => ({ ...d, notes: e.target.value }))}
        />
        <span className="dtc-edit-hint">
          Kept with the override, for whoever finds it later.
        </span>
      </div>

      <div className="dtc-edit-actions">
        <button type="submit" className="btn btn-primary" disabled={saving}>
          {saving ? 'Saving…' : 'Save & re-check'}
        </button>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={handleCancel}
          disabled={saving}
        >
          Cancel
        </button>
        {data.has_override && (
          <button
            type="button"
            className="btn-link btn-link-danger dtc-edit-resetall"
            onClick={onResetAll}
            disabled={saving}
          >
            Reset all to defaults
          </button>
        )}
        {dirty && <span className="dtc-edit-dirty">unsaved changes</span>}
      </div>
    </form>
  )
}
