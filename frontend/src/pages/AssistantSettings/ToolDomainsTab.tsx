import { useEffect, useState } from 'react'
import { getSettings, getToolCatalog, updateSettings } from '@/services/api'
import type { AssistantToolCatalog } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'

/** Build the minimal `tool_domain_overrides` full-replace map: only keys
 * whose desired state differs from the domain's own `default_enabled` need
 * to be sent — an absent key already resolves to the default. */
export function buildDomainOverrides(
  catalog: AssistantToolCatalog,
  domainEnabled: Record<string, boolean>,
): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const domain of catalog.domains) {
    const desired = domainEnabled[domain.key]
    if (desired !== undefined && desired !== domain.default_enabled) {
      out[domain.key] = desired
    }
  }
  return out
}

const ToolDomainsTab = () => {
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<AssistantToolCatalog | null>(null)
  const [domainEnabled, setDomainEnabled] = useState<Record<string, boolean>>(
    {},
  )
  const [toolOverrides, setToolOverrides] = useState<Record<string, boolean>>(
    {},
  )
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.all([getToolCatalog(), getSettings()])
      .then(([toolCatalog, settings]) => {
        if (cancelled) return
        setCatalog(toolCatalog)
        setDomainEnabled(
          Object.fromEntries(
            toolCatalog.domains.map((d) => [d.key, d.enabled]),
          ),
        )
        setToolOverrides({ ...settings.tool_overrides })
      })
      .catch((error) => {
        if (cancelled) return
        setLoadError(getErrorMessage(error, 'Failed to load tool catalog.'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const toggleDomain = (key: string) => {
    setDomainEnabled((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toggleExpanded = (key: string) => {
    setExpanded((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toggleTool = (domainKey: string, toolName: string) => {
    const domainState = domainEnabled[domainKey]
    setToolOverrides((prev) => {
      const current = prev[toolName] ?? domainState
      const next = !current
      const draft = { ...prev }
      if (next === domainState) {
        delete draft[toolName]
      } else {
        draft[toolName] = next
      }
      return draft
    })
  }

  const handleSave = async () => {
    if (!catalog) return
    setSaving(true)
    setSaveError(null)
    try {
      const updated = await updateSettings({
        tool_domain_overrides: buildDomainOverrides(catalog, domainEnabled),
        tool_overrides: toolOverrides,
      })
      // Refresh the catalog against the newly-saved settings so `enabled`
      // (and hence the checkbox state) reflects the server's resolution.
      const refreshedCatalog = await getToolCatalog()
      setCatalog(refreshedCatalog)
      setDomainEnabled(
        Object.fromEntries(
          refreshedCatalog.domains.map((d) => [d.key, d.enabled]),
        ),
      )
      setToolOverrides({ ...updated.tool_overrides })
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (error) {
      setSaveError(getErrorMessage(error, 'Failed to save tool domains.'))
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <div className="assistant-settings-status">Loading…</div>
  }

  if (loadError || !catalog) {
    return (
      <div className="assistant-settings-status assistant-error">
        {loadError || 'Failed to load tool catalog.'}
      </div>
    )
  }

  return (
    <div className="assistant-settings-body">
      <p className="assistant-settings-status">
        Choose which groups of platform tools the assistant may call. A domain
        toggle sets the default for every tool in that group; expand a row to
        override individual tools.
      </p>

      {catalog.truncated && (
        <div className="assistant-settings-status assistant-error">
          The enabled tool set exceeds the model's tool-call limit (
          {catalog.max_tools} tools). The following domain(s) were dropped in
          full to stay under the limit — disable some other domains to bring
          them back:{' '}
          {catalog.dropped_domain_keys.length > 0
            ? catalog.dropped_domain_keys.join(', ')
            : 'none'}
          .
        </div>
      )}

      <ul className="asst-domain-list">
        {catalog.domains.map((domain) => {
          const isExpanded = !!expanded[domain.key]
          const enabled = !!domainEnabled[domain.key]
          return (
            <li key={domain.key} className="asst-domain-row">
              <div className="asst-domain-row__main">
                <label className="asst-domain-row__checkbox">
                  <input
                    type="checkbox"
                    checked={enabled}
                    onChange={() => toggleDomain(domain.key)}
                  />
                  <span className="asst-domain-row__label">{domain.label}</span>
                </label>
                <span className="asst-domain-row__count">
                  {domain.tool_count} tool
                  {domain.tool_count === 1 ? '' : 's'}
                </span>
                <button
                  type="button"
                  className="assistant-settings-link-button"
                  onClick={() => toggleExpanded(domain.key)}
                >
                  {isExpanded ? 'Hide tools' : 'Show tools'}
                </button>
              </div>
              <p className="asst-domain-row__description">
                {domain.description}
              </p>

              {isExpanded && (
                <ul className="asst-tool-sublist">
                  {domain.tool_names.map((toolName) => {
                    const toolEnabled = toolOverrides[toolName] ?? enabled
                    const isOverride = toolOverrides[toolName] !== undefined
                    return (
                      <li key={toolName}>
                        <label>
                          <input
                            type="checkbox"
                            checked={toolEnabled}
                            onChange={() => toggleTool(domain.key, toolName)}
                          />
                          <span>{toolName}</span>
                          {isOverride && (
                            <span className="asst-tool-override-badge">
                              override
                            </span>
                          )}
                        </label>
                      </li>
                    )
                  })}
                </ul>
              )}
            </li>
          )
        })}
      </ul>

      {catalog.always_on_tools.length > 0 && (
        <p className="assistant-settings-status">
          Always available, regardless of domain settings:{' '}
          {catalog.always_on_tools.join(', ')}.
        </p>
      )}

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

export default ToolDomainsTab
