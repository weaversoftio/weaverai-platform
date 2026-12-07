import type { ReactNode } from 'react'
import type { DumpConfigField, DumpFieldSource } from '@/types/domain'

/** Fallback tooltip text when the backend didn't send a `detail`. */
const SOURCE_TITLES: Record<DumpFieldSource, string | null> = {
  'driver-default': null,
  'component-row': null,
  fallback: null,
  'install-variables': 'From an install variable',
  override: 'Overridden here — the platform uses this instead of the default',
  'live-probe': 'Read from the cluster',
}

export interface ProvenanceFieldProps {
  label: string
  /** The resolved field. `null`/`undefined` renders as "not set". */
  field: DumpConfigField | null | undefined
  /** Span the whole grid row — for selectors and paths. */
  wide?: boolean
  /** Force the monospace value treatment (live-probe values get it anyway). */
  mono?: boolean
  /** A benign absence: "(none)" instead of a value, no failure styling. */
  missing?: boolean
  /** The one field that explains the failure. At most one per panel. */
  bad?: boolean
  /** Short right-aligned note, e.g. "matched 0 pods". */
  badNote?: string
  /** Present only for overridden fields: PUT without this key. */
  onReset?: () => void
  /** Trailing controls on the value row (Copy, a pod phase dot, …). */
  children?: ReactNode
}

/**
 * One row of the resolved-config grid, and the single place the provenance
 * treatment is decided.
 *
 * The rule that keeps the panel calm: **the common case gets no marker**.
 * `driver-default`, `component-row` and `fallback` — around nine fields in ten
 * — render completely plain. Only `install-variables` (dotted underline),
 * `override` (accent dot + reset) and `live-probe` (mono + hollow dot) are
 * marked, because only those three change how you'd debug the row.
 *
 * Uses a native `title` rather than `InfoTooltip`, which returns null when the
 * contextual-help flag is off and would silently drop this text.
 */
export default function ProvenanceField({
  label,
  field,
  wide,
  mono,
  missing,
  bad,
  badNote,
  onReset,
  children,
}: ProvenanceFieldProps): JSX.Element {
  const source = field?.source
  const isOverride = source === 'override'
  const isInstallVar = source === 'install-variables'
  const isProbe = source === 'live-probe'

  const raw = field?.value ?? null
  const hasValue = raw !== null && raw !== ''
  const display = hasValue ? raw : bad ? 'not found' : missing ? '(none)' : '—'

  const title =
    isOverride || isInstallVar || isProbe
      ? field?.detail || (source ? SOURCE_TITLES[source] : null) || undefined
      : field?.detail || undefined

  const rowClass = [
    'dtc-field',
    wide ? 'dtc-field--wide' : '',
    bad ? 'dtc-field--bad' : '',
    isOverride ? 'dtc-field--overridden' : '',
  ]
    .filter(Boolean)
    .join(' ')

  const valueClass = [
    'dtc-value',
    mono || isProbe || isInstallVar ? 'dtc-value--mono' : '',
    isInstallVar ? 'dtc-value--from-var' : '',
    !hasValue ? 'dtc-value--empty' : '',
    bad ? 'dtc-value--bad' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={rowClass}>
      <div className="dtc-field-head">
        {isOverride && (
          <span
            className="dtc-marker dtc-marker--override"
            title="Overridden here"
            aria-hidden="true"
          />
        )}
        {isProbe && (
          <span
            className="dtc-marker dtc-marker--probe"
            title={title || 'Read from the cluster'}
            aria-hidden="true"
          />
        )}
        <span className="dtc-field-label">{label}</span>
        {bad && (
          <span
            className="dtc-field-bang"
            title={badNote || 'This is what breaks the dump'}
          >
            !
          </span>
        )}
        {isOverride && <span className="dtc-field-tag">overridden</span>}
        {onReset && (
          <button
            type="button"
            className="dtc-field-reset"
            onClick={onReset}
            title={`Reset ${label.toLowerCase()} to the inherited default`}
            aria-label={`Reset ${label.toLowerCase()} to the inherited default`}
          >
            ↺
          </button>
        )}
      </div>
      <div className="dtc-field-body">
        <span className={valueClass} title={title}>
          {display}
        </span>
        {children}
        {badNote && <span className="dtc-field-note">{badNote}</span>}
      </div>
      {field?.default_value && isOverride && (
        <div className="dtc-field-default">
          default:{' '}
          <span className="dtc-value--mono">{field.default_value}</span>
        </div>
      )}
    </div>
  )
}
