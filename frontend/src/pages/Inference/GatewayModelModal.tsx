import { useEffect, useMemo, useState } from 'react'
import {
  createGatewayModel,
  getGatewayCatalog,
  testGatewayModel,
  updateGatewayModel,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import type {
  GatewayCatalogField,
  GatewayCatalogProvider,
  GatewayLimits,
  GatewayModelCreate,
  GatewayModelEntry,
  GatewayTestResult,
} from '@/types/domain'
import './Inference.css'

export interface GatewayModelModalProps {
  editing?: GatewayModelEntry
  onClose: () => void
  /** For a new model, the entry as the user entered it (to show before the gateway lists it). */
  onSaved: (saved?: GatewayModelEntry) => void
}

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]*$/
const MODES = ['chat', 'embedding', 'image_generation', 'audio_transcription']
const PERIODS = [
  { value: '', label: 'No reset' },
  { value: '1d', label: 'Daily' },
  { value: '7d', label: 'Weekly' },
  { value: '30d', label: 'Monthly' },
]
const GENERIC_EDIT_FIELDS: GatewayCatalogField[] = [
  {
    key: 'api_key',
    label: 'API key',
    required: false,
    secret: true,
    placeholder: '',
  },
  {
    key: 'api_base',
    label: 'API base URL',
    required: false,
    secret: false,
    placeholder: '',
  },
]

const toNum = (s: string): number | null => {
  const n = Number(s)
  return s.trim() !== '' && Number.isFinite(n) ? n : null
}

export default function GatewayModelModal({
  editing,
  onClose,
  onSaved,
}: GatewayModelModalProps) {
  const isEdit = Boolean(editing)
  const [providers, setProviders] = useState<GatewayCatalogProvider[] | null>(
    null,
  )
  const [loadError, setLoadError] = useState(false)
  const [step, setStep] = useState(isEdit ? 3 : 1)
  const [providerId, setProviderId] = useState(editing?.provider ?? '')
  const [providerFilter, setProviderFilter] = useState('')
  const [modelId, setModelId] = useState('')
  const [modelFilter, setModelFilter] = useState('')
  const [customModel, setCustomModel] = useState(false)
  const [customMode, setCustomMode] = useState('chat')
  const [displayName, setDisplayName] = useState(editing?.model_name ?? '')
  const [creds, setCreds] = useState<Record<string, string>>({})
  const [budget, setBudget] = useState(
    editing?.max_budget != null ? String(editing.max_budget) : '',
  )
  const [period, setPeriod] = useState(editing?.budget_duration ?? '')
  const [rpm, setRpm] = useState(
    editing?.rpm != null ? String(editing.rpm) : '',
  )
  const [tpm, setTpm] = useState(
    editing?.tpm != null ? String(editing.tpm) : '',
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [testResult, setTestResult] = useState<GatewayTestResult | null>(null)

  useEffect(() => {
    let cancelled = false
    getGatewayCatalog()
      .then((res) => !cancelled && setProviders(res.providers))
      .catch(() => !cancelled && setLoadError(true))
    return () => {
      cancelled = true
    }
  }, [])

  const provider = providers?.find((p) => p.id === providerId)
  const fields: GatewayCatalogField[] = isEdit
    ? (provider?.fields ?? GENERIC_EDIT_FIELDS).map((f) => ({
        ...f,
        required: false,
      }))
    : (provider?.fields ?? [])
  const catalogModel = provider?.models.find((m) => m.id === modelId)
  const mode = customModel ? customMode : (catalogModel?.mode ?? 'chat')

  const filteredProviders = useMemo(
    () =>
      (providers ?? []).filter((p) =>
        p.label.toLowerCase().includes(providerFilter.trim().toLowerCase()),
      ),
    [providers, providerFilter],
  )
  const filteredModels = useMemo(
    () =>
      (provider?.models ?? [])
        .filter((m) =>
          m.id.toLowerCase().includes(modelFilter.trim().toLowerCase()),
        )
        .slice(0, 300),
    [provider, modelFilter],
  )

  const nameOk = NAME_RE.test(displayName) && displayName.length <= 128
  const credsOk = fields.every(
    (f) => !f.required || (creds[f.key] ?? '').trim() !== '',
  )
  const budgetNum = toNum(budget)
  const limitsOk = !(period && budgetNum == null)

  const stepValid =
    step === 1
      ? Boolean(providerId)
      : step === 2
        ? modelId.trim() !== ''
        : step === 3
          ? nameOk && credsOk
          : limitsOk

  const limits = (): GatewayLimits => ({
    max_budget: budgetNum,
    budget_duration: budgetNum != null && period ? period : null,
    rpm: toNum(rpm),
    tpm: toNum(tpm),
  })

  const cleanCreds = () =>
    Object.fromEntries(
      Object.entries(creds)
        .map(([k, v]) => [k, v.trim()] as const)
        .filter(([, v]) => v !== ''),
    )

  const payload = (): GatewayModelCreate => ({
    display_name: displayName,
    provider: providerId,
    model: modelId.trim(),
    credentials: cleanCreds(),
    limits: limits(),
    mode,
  })

  const runTest = async () => {
    setBusy(true)
    setError(null)
    setTestResult(null)
    try {
      setTestResult(await testGatewayModel(payload()))
    } catch (err) {
      setError(getErrorMessage(err, 'Connection test failed'))
    } finally {
      setBusy(false)
    }
  }

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      if (isEdit) {
        if (!editing?.model_id) {
          setError('This model cannot be edited')
          return
        }
        await updateGatewayModel(editing.model_id, {
          credentials: cleanCreds(),
          limits: limits(),
        })
      } else {
        const created = await createGatewayModel(payload())
        const lim = limits()
        onSaved({
          model_id: created.model_id,
          model_name: displayName,
          provider: providerId,
          backing_model: modelId.trim(),
          api_base: creds.api_base?.trim() || null,
          mode,
          max_budget: lim.max_budget ?? null,
          budget_duration: lim.budget_duration ?? null,
          rpm: lim.rpm ?? null,
          tpm: lim.tpm ?? null,
          has_api_key: Boolean(creds.api_key?.trim()),
          db_model: true,
        })
        return
      }
      onSaved()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to save the model'))
    } finally {
      setBusy(false)
    }
  }

  const lastStep = 4
  const firstStep = isEdit ? 3 : 1

  return (
    <div className="modal-overlay">
      <div
        className="modal-content gw-modal"
        role="dialog"
        aria-label={isEdit ? 'Edit gateway model' : 'Add gateway model'}
      >
        <div className="modal-header">
          <h2>
            {isEdit ? `Edit ${editing?.model_name}` : 'Add gateway model'}
          </h2>
          <button
            type="button"
            className="modal-close"
            aria-label="Close"
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="modal-body gw-body">
          {loadError && (
            <div className="gw-error">
              Could not load providers. Is the gateway installed?
            </div>
          )}
          {!providers && !loadError && <div>Loading…</div>}
          {providers && step === 1 && (
            <div className="gw-step">
              <h3>1. Provider</h3>
              <input
                aria-label="Search providers"
                placeholder="Search providers"
                value={providerFilter}
                onChange={(e) => setProviderFilter(e.target.value)}
              />
              <select
                aria-label="Provider"
                size={6}
                value={providerId}
                onChange={(e) => {
                  setProviderId(e.target.value)
                  setModelId('')
                  setCustomModel(false)
                  setCreds({})
                }}
              >
                {filteredProviders.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </div>
          )}
          {providers && step === 2 && provider && (
            <div className="gw-step">
              <h3>2. Model</h3>
              {!customModel && (
                <>
                  <input
                    aria-label="Search models"
                    placeholder="Search models"
                    value={modelFilter}
                    onChange={(e) => setModelFilter(e.target.value)}
                  />
                  <select
                    aria-label="Model"
                    size={6}
                    value={modelId}
                    onChange={(e) => setModelId(e.target.value)}
                  >
                    {filteredModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                      </option>
                    ))}
                  </select>
                </>
              )}
              <label className="gw-check">
                <input
                  type="checkbox"
                  checked={customModel}
                  onChange={(e) => {
                    setCustomModel(e.target.checked)
                    setModelId('')
                  }}
                />
                Use a custom model ID
              </label>
              {customModel && (
                <>
                  <label>
                    Model ID
                    <input
                      value={modelId}
                      onChange={(e) => setModelId(e.target.value)}
                    />
                  </label>
                  <label>
                    Mode
                    <select
                      aria-label="Mode"
                      value={customMode}
                      onChange={(e) => setCustomMode(e.target.value)}
                    >
                      {MODES.map((m) => (
                        <option key={m} value={m}>
                          {m}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              )}
            </div>
          )}
          {providers && step === 3 && (
            <div className="gw-step">
              <h3>
                {isEdit ? 'Name and credentials' : '3. Name and credentials'}
              </h3>
              {isEdit && (
                <p className="gw-hint">
                  {editing?.provider} · {editing?.backing_model}
                </p>
              )}
              <label>
                Display name
                <input
                  value={displayName}
                  readOnly={isEdit}
                  onChange={(e) => {
                    setDisplayName(e.target.value)
                    setTestResult(null)
                  }}
                />
              </label>
              {displayName !== '' && !nameOk && (
                <div className="gw-error">
                  Use letters, numbers, dots, dashes, underscores or colons,
                  starting with a letter or number.
                </div>
              )}
              {fields.map((f) => (
                <label key={f.key}>
                  {f.label}
                  <input
                    type={f.secret ? 'password' : 'text'}
                    autoComplete="off"
                    value={creds[f.key] ?? ''}
                    placeholder={isEdit ? 'Leave blank to keep' : f.placeholder}
                    onChange={(e) => {
                      setCreds({ ...creds, [f.key]: e.target.value })
                      setTestResult(null)
                    }}
                  />
                </label>
              ))}
            </div>
          )}
          {providers && step === 4 && (
            <div className="gw-step">
              <h3>{isEdit ? 'Limits' : '4. Limits (optional)'}</h3>
              {isEdit && (
                <p className="gw-hint">
                  Limits can be changed here but not cleared — delete and re-add
                  the model to remove a limit.
                </p>
              )}
              <label>
                Budget (USD)
                <input
                  type="number"
                  min={0}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                />
              </label>
              <label>
                Budget period
                <select
                  value={period}
                  onChange={(e) => setPeriod(e.target.value)}
                >
                  {PERIODS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>
              {!limitsOk && (
                <div className="gw-error">
                  A budget period needs a budget amount.
                </div>
              )}
              <label>
                Requests per minute
                <input
                  type="number"
                  min={1}
                  value={rpm}
                  onChange={(e) => setRpm(e.target.value)}
                />
              </label>
              <label>
                Tokens per minute
                <input
                  type="number"
                  min={1}
                  value={tpm}
                  onChange={(e) => setTpm(e.target.value)}
                />
              </label>
            </div>
          )}
          {!isEdit && (step === 3 || step === lastStep) && testResult && (
            <div
              role="status"
              className={`gw-result gw-result-${
                testResult.ok === true
                  ? 'ok'
                  : testResult.ok === false
                    ? 'fail'
                    : 'info'
              }`}
            >
              {testResult.message}
            </div>
          )}
          {error && <div className="gw-error">{error}</div>}
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          {step > firstStep && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setStep(step - 1)}
            >
              Back
            </button>
          )}
          {!isEdit && (step === 3 || step === lastStep) && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy || !(step === 3 ? nameOk && credsOk : limitsOk)}
              onClick={() => void runTest()}
            >
              Test connection
            </button>
          )}
          {step < lastStep && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!stepValid}
              onClick={() => setStep(step + 1)}
            >
              Next
            </button>
          )}
          {step === lastStep && (
            <>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || !limitsOk}
                onClick={() => void save()}
              >
                {isEdit ? 'Save' : 'Add'}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
