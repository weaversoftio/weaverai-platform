import { useEffect, useState } from 'react'
import { listN8nInstances, upsertN8nInstance } from '@/services/api'
import type { N8nInstance } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'

const DEFAULT_NAME = 'n8n'

/** Credential/instance-settings surface for the assistant's `n8n_*` tool
 * domain -- workflow/execution browsing itself is assistant-tool-driven, not
 * a dedicated UI feature here. See `backend/app/api/n8n.py`. */
const N8nTab = () => {
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [instance, setInstance] = useState<N8nInstance | null>(null)

  const [baseUrl, setBaseUrl] = useState('')
  const [namespace, setNamespace] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let cancelled = false
    listN8nInstances()
      .then((rows) => {
        if (cancelled) return
        const existing =
          rows.find((r) => r.name === DEFAULT_NAME) ?? rows[0] ?? null
        setInstance(existing)
        setBaseUrl(existing?.base_url || '')
        setNamespace(existing?.namespace || '')
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(
            getErrorMessage(error, 'Failed to load n8n instance settings.'),
          )
        }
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
      const updated = await upsertN8nInstance({
        name: instance?.name || DEFAULT_NAME,
        base_url: baseUrl.trim() || null,
        namespace: namespace.trim() || null,
        ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
      })
      setInstance(updated)
      setBaseUrl(updated.base_url || '')
      setNamespace(updated.namespace || '')
      setApiKey('')
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (error) {
      setSaveError(
        getErrorMessage(error, 'Failed to save n8n instance settings.'),
      )
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <div className="assistant-settings-status">Loading…</div>
  }

  if (loadError) {
    return (
      <div className="assistant-settings-status assistant-error">
        {loadError}
      </div>
    )
  }

  return (
    <div className="assistant-settings-body">
      <p className="assistant-settings-status">
        Lets the assistant create, inspect, and manage workflows/executions on
        an installed n8n instance via its REST API. This is a
        credential/connection surface only — browsing or building workflows
        happens through the assistant itself, not here.
      </p>

      <div className="asst-n8n-risk-note">
        <strong>Heads up:</strong> an n8n API key has no scoping or expiry — it
        grants full, unscoped access to that n8n instance under whichever n8n
        user created it (not just to whatever the assistant does with it). Treat
        it like a full-access credential and revoke/rotate it in n8n's own UI if
        you ever suspect it leaked.
      </div>

      <div className="assistant-settings-key-row">
        <span
          className={`assistant-settings-badge${instance ? ' configured' : ''}`}
        >
          {instance ? 'Instance configured' : 'Not configured yet'}
        </span>
        {instance && (
          <span
            className={`assistant-settings-badge${instance.has_api_key ? ' configured' : ''}`}
          >
            {instance.has_api_key ? 'API key set' : 'No API key set'}
          </span>
        )}
      </div>

      {instance?.last_error && (
        <div className="assistant-settings-status assistant-error">
          {instance.last_error}
        </div>
      )}

      <label className="assistant-settings-field">
        <span>Base URL override (optional)</span>
        <input
          type="text"
          value={baseUrl}
          onChange={(event) => setBaseUrl(event.target.value)}
          placeholder="http://n8n.automation.svc.cluster.local:5678"
        />
        <div className="assistant-settings-status">
          Leave blank to derive the in-cluster URL from the installed component
          automatically.
        </div>
      </label>

      <label className="assistant-settings-field">
        <span>Namespace (optional)</span>
        <input
          type="text"
          value={namespace}
          onChange={(event) => setNamespace(event.target.value)}
          placeholder="automation"
        />
      </label>

      <label className="assistant-settings-field">
        <span>API key</span>
        <input
          type="password"
          value={apiKey}
          onChange={(event) => setApiKey(event.target.value)}
          placeholder={
            instance?.has_api_key ? 'Replace stored key…' : 'Paste n8n API key…'
          }
        />
        <div className="assistant-settings-status">
          Create one in n8n under Settings → n8n API. Never displayed again once
          saved — leave blank to keep the currently stored key.
        </div>
      </label>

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
          onClick={() => void handleSave()}
          disabled={saving}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
    </div>
  )
}

export default N8nTab
