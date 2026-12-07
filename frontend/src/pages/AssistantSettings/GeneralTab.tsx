import { useEffect, useState } from 'react'
import { getSettings, listModels, updateSettings } from '@/services/api'

/** Model list entries only reliably carry `model_name` — everything else in
 * the LiteLLM `/model/info` response is provider-specific detail we don't
 * need here. */
function extractModelNames(models: Array<Record<string, unknown>>): string[] {
  const names = models
    .map((entry) => entry.model_name)
    .filter(
      (name): name is string => typeof name === 'string' && name.length > 0,
    )
  return Array.from(new Set(names))
}

/** Model select, system-prompt-extra textarea, custom API base, and API key
 * set/replace/clear flow — a straight lift of the former
 * `AssistantSettingsModal` body into this tab, same behavior/API calls. */
const GeneralTab = () => {
  const [loading, setLoading] = useState(true)
  const [modelNames, setModelNames] = useState<string[]>([])
  const [modelsError, setModelsError] = useState<string | null>(null)
  const [modelName, setModelName] = useState('')
  const [promptExtra, setPromptExtra] = useState('')
  const [apiBase, setApiBase] = useState('')
  const [hasApiKey, setHasApiKey] = useState(false)
  const [editingKey, setEditingKey] = useState(false)
  const [apiKey, setApiKey] = useState('')
  const [clearApiKey, setClearApiKey] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let cancelled = false

    listModels()
      .then((response) => {
        if (cancelled) return
        setModelNames(extractModelNames(response.models))
      })
      .catch((error) => {
        if (cancelled) return
        console.error('Failed to load assistant models:', error)
        setModelsError(
          error?.response?.status === 502
            ? 'The LiteLLM gateway is not installed or unreachable.'
            : 'Failed to load the deployed model list.',
        )
      })

    getSettings()
      .then((settings) => {
        if (cancelled) return
        setModelName(settings.model_name || '')
        setPromptExtra(settings.system_prompt_extra || '')
        setApiBase(settings.api_base || '')
        setHasApiKey(!!settings.has_api_key)
      })
      .catch((error) => {
        if (!cancelled)
          console.error('Failed to load assistant settings:', error)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [])

  const handleSave = async () => {
    setSaving(true)
    setSaveError(null)
    try {
      const updated = await updateSettings({
        model_name: modelName.trim() || null,
        system_prompt_extra: promptExtra.trim() || null,
        api_base: apiBase.trim() || null,
        ...(editingKey && apiKey.trim()
          ? { api_key: apiKey.trim() }
          : clearApiKey
            ? { api_key: '' }
            : {}),
      })
      setModelName(updated.model_name || '')
      setPromptExtra(updated.system_prompt_extra || '')
      setApiBase(updated.api_base || '')
      setHasApiKey(!!updated.has_api_key)
      setEditingKey(false)
      setApiKey('')
      setClearApiKey(false)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (error) {
      console.error('Failed to save assistant settings:', error)
      setSaveError('Failed to save settings.')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <div className="assistant-settings-status">Loading…</div>
  }

  return (
    <div className="assistant-settings-body">
      <label className="assistant-settings-field">
        <span>Model</span>
        {modelsError ? (
          <div className="assistant-settings-status assistant-error">
            {modelsError}
          </div>
        ) : (
          <select
            value={modelName}
            onChange={(event) => setModelName(event.target.value)}
          >
            <option value="">Auto (first available model)</option>
            {modelNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        )}
      </label>

      <label className="assistant-settings-field">
        <span>Extra system prompt (optional)</span>
        <textarea
          value={promptExtra}
          onChange={(event) => setPromptExtra(event.target.value)}
          rows={4}
          placeholder="Extra instructions to append to the assistant's system prompt…"
        />
      </label>

      <label className="assistant-settings-field">
        <span>Custom API base URL (optional)</span>
        <input
          type="text"
          value={apiBase}
          onChange={(event) => setApiBase(event.target.value)}
          placeholder="https://api.openai.com/v1"
        />
        <div className="assistant-settings-status">
          When set, the assistant calls this OpenAI-compatible endpoint instead
          of the platform's LiteLLM gateway.
        </div>
      </label>

      <div className="assistant-settings-field">
        <span>API key</span>
        <div className="assistant-settings-key-row">
          <span
            className={`assistant-settings-badge${hasApiKey ? ' configured' : ''}`}
          >
            {hasApiKey ? 'API key configured' : 'No API key set'}
          </span>
          <button
            type="button"
            className="assistant-settings-link-button"
            onClick={() => {
              setEditingKey(true)
              setClearApiKey(false)
              setApiKey('')
            }}
          >
            Set/Replace key
          </button>
          {hasApiKey && (
            <button
              type="button"
              className="assistant-settings-link-button"
              onClick={() => {
                setClearApiKey(true)
                setEditingKey(false)
                setApiKey('')
              }}
            >
              Clear
            </button>
          )}
        </div>
        {editingKey && (
          <input
            type="password"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder="sk-…"
            autoFocus
          />
        )}
        {clearApiKey && (
          <div className="assistant-settings-status">
            The stored key will be cleared on save.
          </div>
        )}
      </div>

      {saveError && (
        <div className="assistant-settings-status assistant-error">
          {saveError}
        </div>
      )}

      <div className="assistant-settings-footer">
        {saved && <span className="assistant-settings-saved">Saved</span>}
        <button
          type="button"
          className="assistant-settings-save"
          onClick={handleSave}
          disabled={saving}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
    </div>
  )
}

export default GeneralTab
