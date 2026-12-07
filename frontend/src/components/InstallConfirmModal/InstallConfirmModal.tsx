import { useState, useEffect, useCallback } from 'react'
import {
  getCommonBsComponentVariables,
  getDatabaseVariables,
  getGatewayComponentVariables,
  getComponentVariables,
  getCatalogHttpRoutes,
  getGatewayInfo,
  updateComponentFile,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type {
  Catalog,
  ComponentVariable,
  GatewayInfo,
  ManagementType,
} from '@/types/domain'
import InfoTooltip from '@/components/Tooltip/InfoTooltip'
import YamlEditor from '@/components/YamlEditor/YamlEditor'
import {
  HELP_PIPELINE_VAR_NO_DESCRIPTION,
  HELP_HTTPROUTE_HOSTNAME,
  HELP_MAIN_UI_ROUTE_PICKER,
} from '@/content/helpText'
import '../InstallModal/InstallModal.css'

/** Maps an install catalog to the component_type string the management/files API expects. */
const CATALOG_TO_MANAGEMENT_TYPE: Record<Catalog, string> = {
  components: 'components',
  'common-bs': 'common-bs',
  gateway: 'gateway',
  databases: 'databases-catalog',
}

type PipelineVarDef = ComponentVariable | string

interface CatalogHttpRoute {
  name: string
  source_file?: string
  hostnames?: string[]
  [key: string]: unknown
}

interface VarMeta {
  label: string
  description: string
  required: boolean
  type: string
}

const VARIABLE_LOADERS = {
  'common-bs': getCommonBsComponentVariables,
  databases: getDatabaseVariables,
  gateway: getGatewayComponentVariables,
  components: getComponentVariables,
}

/** Build initial install variables from pipeline.yaml defaults. */
function buildVariablesFromPipeline(
  pipelineVars: Record<string, PipelineVarDef> | undefined,
): Record<string, unknown> {
  const vars = pipelineVars || {}
  const out: Record<string, unknown> = {}
  Object.keys(vars).forEach((key) => {
    const varDef = vars[key]
    if (typeof varDef === 'object' && varDef.default !== undefined) {
      out[key] = varDef.default
    } else if (typeof varDef === 'string') {
      out[key] = varDef
    }
  })
  return out
}

/**
 * Derive the default HTTPRoute hostname from the Gateway's wildcard pattern:
 * `<component>.<gateway-domain>` (wildcard) or `<component>.<namespace>.<gateway-domain>`.
 * Returns null when the Gateway is not installed / has no pattern (fall back to pipeline default).
 */
function deriveHttpRouteHostname(
  componentName: string,
  gatewayInfo: GatewayInfo | null,
  namespace: unknown,
): string | null {
  const pattern = gatewayInfo?.hostname_pattern
  if (!gatewayInfo?.installed || typeof pattern !== 'string' || !pattern) {
    return null
  }
  const isWildcard = pattern.startsWith('*.')
  const domain = isWildcard ? pattern.slice(2) : pattern
  const ns = namespace || 'platform'
  return isWildcard
    ? `${componentName.toLowerCase()}.${domain}`
    : `${componentName.toLowerCase()}.${ns}.${domain}`
}

function getVarMeta(name: string, varDef: PipelineVarDef | undefined): VarMeta {
  if (varDef && typeof varDef === 'object') {
    return {
      label: varDef.description || name,
      description: varDef.description || '',
      required: varDef.required !== false,
      type: varDef.type || 'text',
    }
  }
  return {
    label: name,
    description: '',
    required: true,
    type: 'text',
  }
}

function getHttpRouteHostnameHelp(currentRouteName: string): string {
  const routePart = currentRouteName
    ? ` for HTTPRoute "${currentRouteName}"`
    : ''
  return `Public hostname used by the LiteLLM URL${routePart}. Enter host only (no http/https).`
}

function findMissingRequired(
  pipelineVars: Record<string, PipelineVarDef> | undefined,
  variables: Record<string, unknown>,
): string[] {
  const missing: string[] = []
  Object.keys(pipelineVars || {}).forEach((key) => {
    const varDef = (pipelineVars || {})[key]
    if (typeof varDef === 'object' && varDef.required !== false) {
      const v = variables[key]
      if (v === undefined || v === null || v === '') {
        missing.push(key)
      }
    }
  })
  return missing
}

interface InstallConfirmModalProps {
  componentName: string
  catalog?: Catalog
  onClose: () => void
  onConfirm: (payload: {
    variables: Record<string, unknown>
    main_ui_route?: string
    reinstall_upgrade?: boolean
  }) => void
  title?: string
  submitLabel?: string
  reinstallUpgrade?: boolean
}

const InstallConfirmModal = ({
  componentName,
  catalog = 'common-bs',
  onClose,
  onConfirm,
  title,
  submitLabel,
  reinstallUpgrade = false,
}: InstallConfirmModalProps) => {
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pipelineVars, setPipelineVars] = useState<
    Record<string, PipelineVarDef>
  >({})
  const [formData, setFormData] = useState<Record<string, unknown>>({})
  const [hasUi, setHasUi] = useState(false)
  const [catalogRoutes, setCatalogRoutes] = useState<CatalogHttpRoute[]>([])
  const [selectedUiRouteName, setSelectedUiRouteName] = useState('')
  const [valuesYaml, setValuesYaml] = useState('')
  const [originalValuesYaml, setOriginalValuesYaml] = useState('')

  const loadData = useCallback(async () => {
    const getVars = VARIABLE_LOADERS[catalog]
    if (!getVars) {
      setError(`Unknown catalog: ${catalog}`)
      setLoading(false)
      return
    }
    try {
      setLoading(true)
      setError(null)
      const [data, routesRes, gatewayInfo] = await Promise.all([
        getVars(componentName),
        getCatalogHttpRoutes(catalog, componentName).catch(() => ({
          routes: [],
        })),
        getGatewayInfo().catch(() => null),
      ])

      setPipelineVars(data.pipeline_vars || {})
      setValuesYaml(data.values_yaml || '')
      setOriginalValuesYaml(data.values_yaml || '')
      const initialVars = buildVariablesFromPipeline(data.pipeline_vars || {})
      // Restore dynamic default: set the HTTPRoute hostname to <component>.<gateway-domain>,
      // overriding any stale static default baked into pipeline.yaml (e.g. "*.rh.tech").
      if ('HTTPROUTE_HOSTNAME' in (data.pipeline_vars || {})) {
        const derived = deriveHttpRouteHostname(
          componentName,
          gatewayInfo,
          initialVars.NAMESPACE,
        )
        if (derived) initialVars.HTTPROUTE_HOSTNAME = derived
      }
      setFormData(initialVars)
      const hasUiValue = Boolean(
        data.has_ui === true ||
        data.has_ui === 'true' ||
        data.has_ui === 1 ||
        data.has_ui,
      )
      setHasUi(hasUiValue)

      const routes = routesRes?.routes || []
      setCatalogRoutes(routes)
      if (routes.length > 0) {
        setSelectedUiRouteName(routes[0].name || '')
      } else {
        setSelectedUiRouteName('')
      }
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load install options'))
    } finally {
      setLoading(false)
    }
  }, [catalog, componentName])

  useEffect(() => {
    loadData()
  }, [loadData])

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const variables = { ...formData }
    const missing = findMissingRequired(pipelineVars, variables)
    if (missing.length > 0) {
      setError(`Please fill in required fields: ${missing.join(', ')}.`)
      return
    }

    if (hasUi && catalogRoutes.length > 1 && !selectedUiRouteName) {
      setError('Select which route is the main UI (sidebar iframe).')
      return
    }

    let main_ui_route
    if (hasUi) {
      if (catalogRoutes.length === 1) {
        main_ui_route = catalogRoutes[0].name || undefined
      } else if (catalogRoutes.length > 1) {
        main_ui_route = selectedUiRouteName || undefined
      }
    }

    if (valuesYaml !== originalValuesYaml) {
      try {
        setSaving(true)
        setError(null)
        await updateComponentFile(
          CATALOG_TO_MANAGEMENT_TYPE[catalog] as ManagementType,
          componentName,
          'values.yaml',
          valuesYaml,
        )
        setOriginalValuesYaml(valuesYaml)
      } catch (err) {
        setError(getErrorMessage(err, 'Failed to save values.yaml'))
        setSaving(false)
        return
      }
      setSaving(false)
    }

    onConfirm({ variables, main_ui_route, reinstall_upgrade: reinstallUpgrade })
  }

  const handleInputChange = (key: string, value: unknown) => {
    setFormData((prev) => ({ ...prev, [key]: value }))
  }

  const renderPipelineInput = (
    key: string,
    varDef: PipelineVarDef | undefined,
  ) => {
    const meta = getVarMeta(key, varDef)
    const inputType = meta.type === 'number' ? 'number' : 'text'
    const rawValue = formData[key]
    const value = rawValue === undefined || rawValue === null ? '' : rawValue
    const isHttpRouteHostname = key === 'HTTPROUTE_HOSTNAME'
    const effectiveRouteName =
      selectedUiRouteName || catalogRoutes[0]?.name || ''
    const displayLabel = isHttpRouteHostname
      ? 'HTTPRoute URL Hostname'
      : meta.label
    const displayDescription = isHttpRouteHostname
      ? getHttpRouteHostnameHelp(effectiveRouteName)
      : meta.description

    if (meta.type === 'boolean') {
      const checked = rawValue === true || rawValue === 'true'
      return (
        <div key={key} className="form-group">
          <label style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <input
              type="checkbox"
              checked={checked}
              onChange={(ev) => handleInputChange(key, ev.target.checked)}
            />
            <span>{meta.label}</span>
            {meta.required && <span className="required">*</span>}
          </label>
          {meta.description && (
            <small className="form-description">{meta.description}</small>
          )}
        </div>
      )
    }

    return (
      <div key={key} className="form-group">
        <label>
          {displayLabel}
          {meta.required && <span className="required">*</span>}
          {isHttpRouteHostname && (
            <InfoTooltip text={HELP_HTTPROUTE_HOSTNAME} />
          )}
          {!isHttpRouteHostname && !meta.description && (
            <InfoTooltip text={HELP_PIPELINE_VAR_NO_DESCRIPTION} />
          )}
        </label>
        <input
          type={inputType}
          value={value as string | number}
          placeholder={isHttpRouteHostname ? 'litellm.weaverai.io' : undefined}
          onChange={(ev) => {
            const nextValue =
              inputType === 'number' ? ev.target.value : ev.target.value
            handleInputChange(key, nextValue)
          }}
          required={meta.required}
        />
        {displayDescription && (
          <small className="form-description">{displayDescription}</small>
        )}
      </div>
    )
  }

  const heading = title || `Install ${componentName}`

  if (loading) {
    return (
      <div className="modal-overlay" onClick={onClose}>
        <div className="modal-content" onClick={(ev) => ev.stopPropagation()}>
          <div className="modal-header">
            <h2>{heading}</h2>
            <button type="button" className="modal-close" onClick={onClose}>
              ×
            </button>
          </div>
          <div className="modal-body">
            <div>Loading…</div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" onClick={(ev) => ev.stopPropagation()}>
        <div className="modal-header">
          <h2>{heading}</h2>
          <button type="button" className="modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-body">
          {error && <div className="error-message">{error}</div>}

          <form onSubmit={handleSubmit}>
            {Object.keys(pipelineVars).length > 0 && (
              <div className="form-section" style={{ marginTop: 0 }}>
                <p
                  style={{
                    fontSize: '0.95rem',
                    color: 'var(--text-secondary)',
                    marginTop: 0,
                  }}
                >
                  Configure install variables:
                </p>
                {Object.keys(pipelineVars).map((key) =>
                  renderPipelineInput(key, pipelineVars[key]),
                )}
              </div>
            )}

            {!hasUi && (
              <p style={{ marginTop: 0, color: 'var(--text-secondary)' }}>
                Run the install pipeline for <strong>{componentName}</strong>?
              </p>
            )}

            {hasUi && catalogRoutes.length === 0 && (
              <>
                <div
                  className="error-message"
                  style={{
                    backgroundColor: 'var(--warning-bg)',
                    borderColor: 'var(--warning-border)',
                    color: 'var(--warning-fg)',
                  }}
                >
                  <strong>Heads up:</strong> This app is marked with a web UI,
                  but no <code>HTTPRoute</code> manifest was found under its
                  catalog files. The sidebar iframe may not work until an
                  HTTPRoute is applied by the pipeline or added to the catalog.
                </div>
                <p
                  style={{ marginTop: '1rem', color: 'var(--text-secondary)' }}
                >
                  Run the install pipeline for <strong>{componentName}</strong>{' '}
                  anyway?
                </p>
              </>
            )}

            {hasUi && catalogRoutes.length > 0 && (
              <div className="form-section" style={{ marginTop: 0 }}>
                <p
                  style={{
                    fontSize: '0.95rem',
                    color: 'var(--text-secondary)',
                    marginTop: 0,
                  }}
                >
                  Run the install pipeline for <strong>{componentName}</strong>?
                  Choose the <strong>main UI</strong> route (sidebar iframe):
                  <InfoTooltip text={HELP_MAIN_UI_ROUTE_PICKER} />
                </p>
                {catalogRoutes.map((r) => (
                  <label
                    key={r.name}
                    style={{
                      display: 'block',
                      marginBottom: '0.5rem',
                      cursor: 'pointer',
                    }}
                  >
                    <input
                      type="radio"
                      name="main_ui_route"
                      value={r.name}
                      checked={selectedUiRouteName === r.name}
                      onChange={() => setSelectedUiRouteName(r.name)}
                    />{' '}
                    <strong>{r.name}</strong>
                    {r.source_file && (
                      <span
                        style={{
                          color: 'var(--text-secondary)',
                          fontSize: '0.85rem',
                        }}
                      >
                        {' '}
                        — {r.source_file}
                      </span>
                    )}
                    {Array.isArray(r.hostnames) && r.hostnames.length > 0 && (
                      <div
                        style={{
                          marginLeft: '1.5rem',
                          fontSize: '0.85rem',
                          color: 'var(--text-secondary)',
                        }}
                      >
                        {r.hostnames.join(', ')}
                      </div>
                    )}
                  </label>
                ))}
              </div>
            )}

            {valuesYaml && (
              <div className="form-section">
                <p
                  style={{
                    fontSize: '0.95rem',
                    color: 'var(--text-secondary)',
                  }}
                >
                  values.yaml
                </p>
                <YamlEditor
                  value={valuesYaml}
                  onChange={setValuesYaml}
                  originalValue={originalValuesYaml}
                  filename="values.yaml"
                  rows={20}
                />
              </div>
            )}

            <div
              className="modal-actions"
              style={{ marginTop: '1rem', display: 'flex', gap: '8px' }}
            >
              <button
                type="button"
                className="btn btn-secondary"
                onClick={onClose}
                disabled={saving}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Saving…' : submitLabel || 'Confirm install'}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

export default InstallConfirmModal
