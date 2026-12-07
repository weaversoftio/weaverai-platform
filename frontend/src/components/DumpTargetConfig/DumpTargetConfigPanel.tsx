import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useAuth } from '@/auth/AuthContext'
import { useFeatures } from '@/contexts/FeaturesContext'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import CopyButton from '@/components/CopyButton/CopyButton'
import { podStatusClass } from '@/utils/format'
import type {
  DumpConfigDiagnosis,
  DumpConfigField,
  DumpConfigOverrideRequest,
  DumpDiagnosisVerdict,
  DumpMethod,
  DumpOverrideField,
  DumpableTarget,
} from '@/types/domain'
import NearMissHint from './NearMissHint'
import ProvenanceField from './ProvenanceField'
import DumpTargetOverrideForm from './DumpTargetOverrideForm'
import useDumpTargetDiagnose, {
  overrideToRequest,
} from './useDumpTargetDiagnose'
import './DumpTargetConfig.css'

interface VerdictLook {
  label: string
  cls: string
  /** One plain sentence explaining what the verdict means for a dump. */
  blurb: string
}

const VERDICTS: Record<DumpDiagnosisVerdict, VerdictLook> = {
  resolved: {
    label: 'Resolved',
    cls: 'bk-status-ok',
    blurb: 'The dump target resolves to exactly one pod.',
  },
  no_pod: {
    label: 'No pod matched',
    cls: 'bk-status-fail',
    blurb: 'The label selector matched no pods, so every dump fails.',
  },
  ambiguous: {
    label: 'Ambiguous',
    cls: 'bk-status-partial',
    blurb: 'The label selector matched several pods, so the target is unclear.',
  },
  no_cluster: {
    label: 'No cluster',
    cls: 'bk-status-pending',
    blurb:
      'No cluster connection, so only the configured half could be resolved.',
  },
  not_dumpable: {
    label: 'Not dumpable',
    cls: 'bk-status-pending',
    blurb: 'This component has no dump driver.',
  },
  error: {
    label: 'Error',
    cls: 'bk-status-fail',
    blurb: 'The target could not be resolved.',
  },
}

/** Fields the read view can reset individually (a PUT omitting the key). */
type ResettableField = Extract<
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
>

function fmtTime(iso?: string | null): string | null {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return d.toLocaleTimeString()
}

/** A plain string rendered through the same row primitive as resolved fields. */
function plain(value?: string | null): DumpConfigField {
  return { value: value ?? null, source: 'driver-default' }
}

export interface DumpTargetConfigPanelProps {
  dbName: string
  /** Controlled method. Omit to let the panel own the switch. */
  method?: DumpMethod
  onMethodChange?: (m: DumpMethod) => void
  /** Used for the method switcher and the unsupported check. */
  targets?: DumpableTarget[]
  /** Outer chrome only — never the information architecture. */
  variant?: 'card' | 'panel' | 'inline'
  defaultOpen?: boolean
  /** Optional controlled expansion. A broken verdict still forces it open. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
  hideWhenUnsupported?: boolean
  readOnly?: boolean
  onConfigChange?: (d: DumpConfigDiagnosis) => void
  headerActions?: ReactNode
  title?: string
  className?: string
}

/**
 * Everything the platform decided about *where* a database lives, and the one
 * place to change it.
 *
 * Reads `backupEnabled` and `isAdmin` itself, so no host needs a flag check:
 * with the backup flag off it renders nothing and issues no request.
 */
export default function DumpTargetConfigPanel({
  dbName,
  method: methodProp,
  onMethodChange,
  targets,
  variant = 'panel',
  defaultOpen,
  open: openProp,
  onOpenChange,
  hideWhenUnsupported,
  readOnly,
  onConfigChange,
  headerActions,
  title = 'Database',
  className,
}: DumpTargetConfigPanelProps): JSX.Element | null {
  const { backupEnabled } = useFeatures()
  const { isAdmin } = useAuth()
  const confirm = useConfirm()
  const baseId = useId()

  const methods = useMemo<DumpMethod[]>(() => {
    const found = (targets || [])
      .filter((t) => t.db_name === dbName)
      .map((t) => t.method || 'db')
    return Array.from(new Set(found))
  }, [targets, dbName])

  const [internalMethod, setInternalMethod] = useState<DumpMethod>(
    methodProp ?? methods[0] ?? 'db',
  )
  const method = methodProp ?? internalMethod
  const selectMethod = (m: DumpMethod) => {
    if (methodProp === undefined) setInternalMethod(m)
    onMethodChange?.(m)
  }

  const {
    data,
    loading,
    error,
    refresh,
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
  } = useDumpTargetDiagnose(dbName, method, { enabled: backupEnabled })

  const [internalOpen, setInternalOpen] = useState(
    defaultOpen ?? variant === 'inline',
  )
  const [credsOpen, setCredsOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const [seed, setSeed] = useState<DumpConfigOverrideRequest>({})
  const [seedKey, setSeedKey] = useState(0)
  const [focusField, setFocusField] = useState<ResettableField | null>(null)
  const [flash, setFlash] = useState<{
    kind: 'ok' | 'warn'
    text: string
  } | null>(null)
  const [podFlash, setPodFlash] = useState(false)
  const flashTimer = useRef<number | undefined>(undefined)
  const podTimer = useRef<number | undefined>(undefined)

  useEffect(
    () => () => {
      window.clearTimeout(flashTimer.current)
      window.clearTimeout(podTimer.current)
    },
    [],
  )

  // A new target resets the transient view state along with the data.
  useEffect(() => {
    setEditing(false)
    setCredsOpen(false)
    setFlash(null)
    setPodFlash(false)
  }, [dbName, method])

  const onConfigChangeRef = useRef(onConfigChange)
  onConfigChangeRef.current = onConfigChange
  useEffect(() => {
    if (data) onConfigChangeRef.current?.(data)
  }, [data])

  const forcedOpen = !!data && data.verdict !== 'resolved'
  const open = forcedOpen || (openProp ?? internalOpen)
  const setOpen = (next: boolean) => {
    if (openProp === undefined) setInternalOpen(next)
    onOpenChange?.(next)
  }

  const showFlash = useCallback((kind: 'ok' | 'warn', text: string) => {
    setFlash({ kind, text })
    window.clearTimeout(flashTimer.current)
    // 6s, matching the app-wide flash pattern — there is no toast provider.
    flashTimer.current = window.setTimeout(() => setFlash(null), 6000)
  }, [])

  /**
   * The payoff of PUT/DELETE returning a fresh diagnosis: the flash is derived
   * from the verdict *transition*, so a save that changed nothing useful says so
   * instead of a generic "Saved".
   */
  const flashFromTransition = useCallback(
    (before: DumpConfigDiagnosis | null, after: DumpConfigDiagnosis) => {
      if (after.verdict === 'resolved') {
        const pod = after.pod || after.matched_pods?.[0]?.name
        const phase = after.matched_pods?.[0]?.phase
        showFlash(
          'ok',
          pod
            ? `Now matches pod ${pod}${phase ? ` (${phase})` : ''}`
            : 'Saved — the dump target now resolves.',
        )
        if (before && before.verdict !== 'resolved') {
          setPodFlash(true)
          window.clearTimeout(podTimer.current)
          podTimer.current = window.setTimeout(() => setPodFlash(false), 1400)
        }
        return
      }
      if (after.verdict === 'no_pod') {
        showFlash(
          'warn',
          `Saved, but the selector still matches 0 pods in namespace "${
            after.namespace?.value ?? ''
          }".`,
        )
        return
      }
      if (after.verdict === 'ambiguous') {
        showFlash(
          'warn',
          `Saved, but the selector matches ${after.match_count} pods — a dump needs exactly one.`,
        )
        return
      }
      if (after.verdict === 'no_cluster') {
        showFlash(
          'warn',
          'Saved. The cluster is unreachable, so this could not be re-checked.',
        )
        return
      }
      showFlash('warn', 'Saved, but the target still does not resolve.')
    },
    [showFlash],
  )

  const runSave = async (override: DumpConfigOverrideRequest) => {
    const before = data
    const fresh = await save(override)
    if (!fresh) return null
    setEditing(false)
    setFocusField(null)
    flashFromTransition(before, fresh)
    return fresh
  }

  const openEdit = (
    focus: ResettableField | null = null,
    extra: DumpConfigOverrideRequest = {},
  ) => {
    setSeed({ ...overrideToRequest(data?.override), ...extra })
    setSeedKey((k) => k + 1)
    setFocusField(focus)
    setEditing(true)
    if (!open) setOpen(true)
  }

  const resetField = async (key: ResettableField) => {
    if (!data?.override) return
    const next = overrideToRequest(data.override)
    delete next[key]
    await runSave(next)
  }

  const resetAll = async () => {
    const ok = await confirm({
      title: 'Reset the dump target?',
      message:
        'Every overridden value goes back to what the platform resolves on its own. Dumps and restores will use the defaults again.',
      confirmLabel: 'Reset to defaults',
      danger: true,
    })
    if (!ok) return
    const before = data
    const fresh = await clear()
    if (!fresh) return
    setEditing(false)
    flashFromTransition(before, fresh)
  }

  // ---- gates (after every hook, so the hook order never changes) -----------

  if (!backupEnabled) return null

  const notInTargets =
    !!targets &&
    targets.length > 0 &&
    !targets.some((t) => t.db_name === dbName)
  // A card sits inside someone else's page: an empty "Not dumpable" card there
  // is noise, so it removes itself. Panels/inline surfaces say it out loud.
  if (data?.verdict === 'not_dumpable' && variant === 'card') return null
  if (
    hideWhenUnsupported &&
    (data?.verdict === 'not_dumpable' || notInTargets)
  ) {
    return null
  }

  const chrome =
    variant === 'card'
      ? 'component-card dtc dtc--card'
      : variant === 'panel'
        ? 'bk-panel dtc dtc--panel'
        : 'dtc dtc--inline'
  const rootClass = `${chrome}${className ? ` ${className}` : ''}`
  const bodyId = `${baseId}-body`
  const credsId = `${baseId}-creds`
  const editId = `${baseId}-edit`

  if (loading && !data) {
    return (
      <div className={rootClass}>
        <div className="dtc-header">
          <span className="dtc-title">{title}</span>
        </div>
        <div className="dtc-skel-block" aria-busy="true">
          <div className="dtc-skel dtc-skel-pill" />
          <div className="dtc-skel dtc-skel-line" />
          <div className="dtc-skel dtc-skel-line dtc-skel-line--short" />
        </div>
      </div>
    )
  }

  if (!data) {
    return (
      <div className={rootClass}>
        <div className="dtc-header">
          <span className="dtc-title">{title}</span>
        </div>
        {error ? (
          <div className="error-message dtc-banner" role="alert">
            <span>{error}</span>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={refresh}
            >
              Retry
            </button>
          </div>
        ) : (
          <div className="empty-state">
            No dump configuration is available for {dbName}.
          </div>
        )}
      </div>
    )
  }

  const look = VERDICTS[data.verdict] || VERDICTS.error
  const overrideCount = data.overridden_fields?.length || 0
  const probedAt = fmtTime(data.probed_at)
  const canEdit = isAdmin && !readOnly && data.verdict !== 'not_dumpable'
  const badField: ResettableField | null =
    data.verdict === 'no_pod' || data.verdict === 'ambiguous'
      ? 'label_selector'
      : null
  const podPhase = data.matched_pods?.[0]?.phase
  const overriddenSet = new Set<string>(data.overridden_fields || [])
  const resetFor = (key: ResettableField) =>
    canEdit && overriddenSet.has(key) ? () => void resetField(key) : undefined

  const engineField: DumpConfigField = {
    value: data.engine,
    source: data.override?.engine
      ? 'override'
      : /database_url|database_env/i.test(data.engine_source || '')
        ? 'live-probe'
        : 'driver-default',
    detail: data.engine_source ? `detected: ${data.engine_source}` : null,
  }
  const podField: DumpConfigField = {
    value: data.pod ?? null,
    source: 'live-probe',
    detail: probedAt ? `Read from the cluster at ${probedAt}` : null,
  }

  const selectorValue = data.label_selector?.value || ''
  const strip = [
    `${data.namespace?.value ?? '?'}/${data.release_name?.value ?? '?'}`,
    selectorValue,
  ]
    .filter(Boolean)
    .join(' · ')

  return (
    <div className={rootClass}>
      <div className="dtc-header">
        <div className="dtc-header-main">
          <span className="dtc-title">{title}</span>
          <span
            className={`bk-badge ${look.cls} dtc-verdict`}
            role="status"
            title={look.blurb}
          >
            {look.label}
          </span>
          <span className="dtc-chip">{data.db_name}</span>
          <span className="dtc-chip">{data.method}</span>
          <span className="dtc-chip">{data.engine}</span>
          {overrideCount > 0 && (
            <span
              className="dtc-chip dtc-chip--override"
              title={`Overridden: ${(data.overridden_fields || []).join(', ')}`}
            >
              {overrideCount} override{overrideCount === 1 ? '' : 's'}
            </span>
          )}
        </div>
        <div className="dtc-header-actions">
          {probedAt && <span className="dtc-probed">probed {probedAt}</span>}
          <button
            type="button"
            className="dtc-icon-btn"
            onClick={() => void refresh()}
            title="Re-check against the cluster"
            aria-label="Re-check against the cluster"
            disabled={loading}
          >
            ⟳
          </button>
          {canEdit && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => openEdit()}
            >
              Edit target
            </button>
          )}
          {headerActions}
        </div>
      </div>

      {methods.length > 1 && (
        <div className="dtc-methods" role="tablist" aria-label="Dump method">
          {methods.map((m) => (
            <button
              key={m}
              type="button"
              role="tab"
              aria-selected={m === method}
              className={`dtc-method${m === method ? ' active' : ''}`}
              onClick={() => selectMethod(m)}
            >
              {m}
            </button>
          ))}
        </div>
      )}

      {flash && (
        <div
          className={`dtc-banner dtc-banner--${flash.kind === 'ok' ? 'ok' : 'warn'}`}
        >
          {flash.text}
        </div>
      )}

      {error && (
        <div className="dtc-banner dtc-banner--warn">
          <span>{error}</span>
          <button
            type="button"
            className="btn-link"
            onClick={() => void refresh()}
          >
            Retry
          </button>
        </div>
      )}

      {saveError && !editing && (
        <div className="error-message dtc-banner" role="alert">
          {saveError}
        </div>
      )}

      {!open && (
        <div className="dtc-strip">
          <span className="dtc-strip-mono">{strip}</span>
          <span className="dtc-strip-arrow" aria-hidden="true">
            →
          </span>
          {data.pod ? (
            <>
              <span className="dtc-strip-mono">{data.pod}</span>
              <span
                className={`pod-status-dot ${podStatusClass(podPhase)}`}
                aria-hidden="true"
              />
              <span className="dtc-strip-phase">{podPhase}</span>
            </>
          ) : (
            <span className="dtc-strip-missing">no pod matched</span>
          )}
        </div>
      )}

      {!forcedOpen && (
        <button
          type="button"
          className="dtc-expander"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          <span aria-hidden="true">{open ? '▾' : '▸'}</span>
          {open ? 'Hide resolved dump config' : 'Show resolved dump config'}
        </button>
      )}

      {open && (
        <div className="dtc-body" id={bodyId}>
          {data.verdict !== 'resolved' && (
            <div className="dtc-fail" role="group" aria-label="Why this fails">
              <div className="dtc-fail-head">
                <span aria-hidden="true">⚠</span>
                <span>{look.blurb}</span>
              </div>
              {data.message && (
                <>
                  <pre className="dtc-fail-msg">{data.message}</pre>
                  <CopyButton text={data.message} label="Copy" />
                </>
              )}
              {data.probe_error && (
                <p className="dtc-fail-sub">{data.probe_error}</p>
              )}
              {(data.errors || []).map((e) => (
                <p className="dtc-fail-sub" key={e}>
                  {e}
                </p>
              ))}
            </div>
          )}

          <div className="dtc-group">
            <div className="dtc-group-title">Target</div>
            <div className="dtc-grid">
              <ProvenanceField label="App" field={plain(data.db_name)} />
              <ProvenanceField label="Method" field={plain(data.method)} />
              <ProvenanceField
                label="Engine"
                field={engineField}
                onReset={resetFor('engine')}
              />
            </div>
          </div>

          <div className="dtc-group">
            <div className="dtc-group-title">Location in cluster</div>
            <div className="dtc-grid">
              <ProvenanceField
                label="Namespace"
                field={data.namespace}
                mono
                onReset={resetFor('namespace')}
              />
              <ProvenanceField
                label="Helm release"
                field={data.release_name}
                mono
                onReset={resetFor('release_name')}
              />
              <ProvenanceField
                label="Label selector"
                field={data.label_selector}
                wide
                mono
                bad={badField === 'label_selector'}
                badNote={
                  badField === 'label_selector'
                    ? `matched ${data.match_count} pods`
                    : undefined
                }
                onReset={resetFor('label_selector')}
              >
                {selectorValue && (
                  <CopyButton
                    text={selectorValue}
                    className="dtc-inline-copy"
                  />
                )}
              </ProvenanceField>
              <ProvenanceField
                label="Matched pod"
                field={podField}
                missing={!data.pod}
                mono
              >
                {data.pod && (
                  <span
                    className={`pod-status-dot ${podStatusClass(podPhase)}${
                      podFlash ? ' dtc-pod-flash' : ''
                    }`}
                    aria-hidden="true"
                  />
                )}
                {data.pod && podPhase && (
                  <span className="dtc-field-note">{podPhase}</span>
                )}
              </ProvenanceField>
              <ProvenanceField
                label="Container"
                field={data.container}
                missing={!data.container?.value}
                mono
                onReset={resetFor('container')}
              />
              {data.pod_namespace &&
                data.pod_namespace !== data.namespace?.value && (
                  <ProvenanceField
                    label="Pod namespace"
                    field={{
                      value: data.pod_namespace,
                      source: 'live-probe',
                      detail: 'The exec target lives in another namespace',
                    }}
                    mono
                  />
                )}
            </div>

            {data.near_miss && (
              <NearMissHint
                nearMiss={data.near_miss}
                namespace={data.namespace?.value}
                onUseRelease={(name) =>
                  openEdit('release_name', { release_name: name })
                }
                onEditSelector={() => openEdit('label_selector')}
              />
            )}
          </div>

          {(data.sqlite_db_path || data.postgres) && (
            <div className="dtc-group">
              <div className="dtc-group-title">Data</div>
              <div className="dtc-grid">
                {data.sqlite_db_path && (
                  <ProvenanceField
                    label="SQLite file"
                    field={data.sqlite_db_path}
                    wide
                    mono
                    onReset={resetFor('sqlite_db_path')}
                  />
                )}
                {data.postgres && (
                  <>
                    <ProvenanceField
                      label="Host"
                      field={data.postgres.host}
                      mono
                      onReset={resetFor('pg_host')}
                    />
                    <ProvenanceField
                      label="Port"
                      field={data.postgres.port}
                      mono
                      onReset={resetFor('pg_port')}
                    />
                    <ProvenanceField
                      label="Database"
                      field={data.postgres.dbname}
                      mono
                      onReset={resetFor('pg_dbname')}
                    />
                    <ProvenanceField
                      label="User"
                      field={data.postgres.user}
                      mono
                      onReset={resetFor('pg_user')}
                    />
                  </>
                )}
              </div>
            </div>
          )}

          <div className="dtc-sub">
            <button
              type="button"
              className="dtc-expander dtc-expander--sub"
              aria-expanded={credsOpen}
              aria-controls={credsId}
              onClick={() => setCredsOpen((c) => !c)}
            >
              <span aria-hidden="true">{credsOpen ? '▾' : '▸'}</span>
              Credentials &amp; dump command
            </button>
            {!data.probed && (
              <span className="dtc-sub-note">
                unavailable — nothing was probed
              </span>
            )}
          </div>

          {credsOpen && (
            <div className="dtc-sub-body" id={credsId}>
              <div className="dtc-group">
                <div className="dtc-group-title">Credentials</div>
                <div className="dtc-grid">
                  <ProvenanceField
                    label="Secret"
                    field={plain(data.credentials?.secret_name)}
                    missing={!data.credentials?.secret_name}
                    mono
                    onReset={resetFor('secret_name')}
                  />
                  <ProvenanceField
                    label="Keys resolved"
                    field={plain(
                      (data.credentials?.keys_resolved || []).join(', '),
                    )}
                    missing={!data.credentials?.keys_resolved?.length}
                    mono
                  />
                  {!!data.credentials?.keys_missing?.length && (
                    <ProvenanceField
                      label="Keys missing"
                      field={plain(data.credentials.keys_missing.join(', '))}
                      mono
                      badNote="not found in the secret"
                    />
                  )}
                  <div className="dtc-field">
                    <div className="dtc-field-head">
                      <span className="dtc-field-label">Password</span>
                    </div>
                    <div className="dtc-field-body">
                      <span className="dtc-value dtc-value--mono">
                        {secrets
                          ? secrets.password || '(empty)'
                          : data.credentials?.password_present
                            ? '••••••••'
                            : '(none)'}
                      </span>
                      {isAdmin && (
                        <button
                          type="button"
                          className="btn-link dtc-reveal"
                          aria-pressed={!!secrets}
                          onClick={() =>
                            secrets ? hideSecrets() : void reveal()
                          }
                          disabled={revealing}
                        >
                          {secrets
                            ? 'Hide'
                            : revealing
                              ? 'Revealing…'
                              : 'Reveal'}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
                {data.credentials?.from_app_env && (
                  <p className="dtc-note">
                    These credentials come from the app&apos;s own environment,
                    not from a Kubernetes secret.
                  </p>
                )}
                {data.credentials?.error && (
                  <p className="dtc-note dtc-note--warn">
                    {data.credentials.error}
                  </p>
                )}
                {revealError && (
                  <p className="dtc-note dtc-note--warn">{revealError}</p>
                )}
                {secrets && (
                  <p className="dtc-note dtc-note--warn">
                    Plaintext credentials are on screen. Hide them when you are
                    done.
                  </p>
                )}
                {!isAdmin && (
                  <p className="dtc-note">
                    Only administrators can reveal credentials.
                  </p>
                )}
              </div>

              {(secrets?.dump_command || data.dump_command) && (
                <div className="dtc-group">
                  <div className="dtc-group-title">
                    Dump command
                    {!secrets && data.secrets_redacted && (
                      <span className="dtc-group-note">redacted</span>
                    )}
                  </div>
                  <pre className="dtc-cmd">
                    {secrets?.dump_command || data.dump_command}
                  </pre>
                  <div className="dtc-cmd-actions">
                    <CopyButton
                      text={secrets?.dump_command || data.dump_command || ''}
                    />
                  </div>
                  {(secrets?.restore_command || data.restore_command) && (
                    <>
                      <div className="dtc-group-title">Restore command</div>
                      <pre className="dtc-cmd">
                        {secrets?.restore_command || data.restore_command}
                      </pre>
                      <div className="dtc-cmd-actions">
                        <CopyButton
                          text={
                            secrets?.restore_command ||
                            data.restore_command ||
                            ''
                          }
                        />
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          )}

          {editing && canEdit && (
            <DumpTargetOverrideForm
              id={editId}
              data={data}
              seed={seed}
              seedKey={seedKey}
              focusField={focusField}
              saving={saving}
              saveError={saveError}
              fieldErrors={fieldErrors}
              onSave={(o) => void runSave(o)}
              onCancel={() => {
                setEditing(false)
                setFocusField(null)
              }}
              onResetAll={() => void resetAll()}
            />
          )}

          {!isAdmin && (
            <p className="dtc-note">
              Only administrators can change where the platform looks for this
              database.
            </p>
          )}

          {(data.warnings || []).length > 0 && (
            <ul className="dtc-warnings">
              {data.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}

          <details className="dtc-legend">
            <summary>What do the markers mean?</summary>
            <ul>
              {/* Swatches, not markers: `.dtc-marker--override` must only ever
                  mean a genuinely overridden field. */}
              <li>
                <span
                  className="dtc-swatch dtc-swatch--override"
                  aria-hidden="true"
                />
                Overridden here — this value is stored on the platform and wins
                over what it would resolve on its own.
              </li>
              <li>
                <span
                  className="dtc-swatch dtc-swatch--probe"
                  aria-hidden="true"
                />
                Read from the cluster just now, not from configuration.
              </li>
              <li>
                <span className="dtc-value--from-var">dotted underline</span> —
                came from an install variable. Hover for which one.
              </li>
              <li>
                Unmarked values are the defaults for this kind of database.
              </li>
            </ul>
          </details>
        </div>
      )}
    </div>
  )
}
