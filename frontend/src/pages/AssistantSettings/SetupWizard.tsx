import { useEffect, useState, type MouseEvent } from 'react'
import {
  getSettings,
  getSkillsAllowlist,
  getToolCatalog,
  updateSettings,
  updateSkillsAllowlist,
} from '@/services/api'
import type {
  AssistantSkillEnablement,
  AssistantToolCatalog,
} from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'
import { buildDomainOverrides } from './ToolDomainsTab'

interface SetupWizardProps {
  onClose: () => void
  /** Called after a successful save so the caller can refresh its own tabs'
   * data (the wizard writes through the same endpoints the tabs read). */
  onSaved: () => void
}

interface Preset {
  id: string
  title: string
  description: string
  note?: string
  /** 'all-except-mcp-store' is resolved against the live catalog rather than
   * hardcoded, so a future domain automatically joins "Full admin". */
  domains: string[] | 'all-except-mcp-store'
}

const PRESETS: Preset[] = [
  {
    id: 'cluster-ops',
    title: 'Cluster operations',
    description:
      'Connect, inspect, and manage clusters, components, installations, and GPU Operator.',
    domains: [
      'clusters',
      'components',
      'installations',
      'gpu_operator',
      'management',
    ],
  },
  {
    id: 'inference',
    title: 'Inference & models',
    description:
      'Deploy and manage inference workloads, Hugging Face models, S3 storage, and registry credentials.',
    domains: ['inference', 'huggingface', 's3', 'registry_creds'],
  },
  {
    id: 'full-admin',
    title: 'Full admin (recommended default)',
    description:
      "Everything except the MCP Store tools — this matches the assistant's behavior before this settings feature existed.",
    domains: 'all-except-mcp-store',
  },
  {
    id: 'read-only',
    title: 'Read-only monitoring',
    description: 'Same domains as Full admin.',
    note: "Individual mutating actions still require approval before they run — this preset doesn't restrict tools further, it's a starting point for a monitoring-focused assistant.",
    domains: 'all-except-mcp-store',
  },
]

type Step = 'preset' | 'review' | 'confirm'

function resolvePresetDomainKeys(
  preset: Preset,
  catalog: AssistantToolCatalog,
): Set<string> {
  if (preset.domains === 'all-except-mcp-store') {
    return new Set(
      catalog.domains.filter((d) => d.key !== 'mcp_store').map((d) => d.key),
    )
  }
  return new Set(preset.domains)
}

const SetupWizard = ({ onClose, onSaved }: SetupWizardProps) => {
  const [step, setStep] = useState<Step>('preset')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<AssistantToolCatalog | null>(null)
  const [skills, setSkills] = useState<AssistantSkillEnablement[]>([])

  const [selectedPresetId, setSelectedPresetId] = useState<string>(
    PRESETS[2].id,
  )
  const [domainEnabled, setDomainEnabled] = useState<Record<string, boolean>>(
    {},
  )
  const [skillEnabled, setSkillEnabled] = useState<Record<string, boolean>>({})

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([getToolCatalog(), getSkillsAllowlist(), getSettings()])
      .then(([toolCatalog, skillRows]) => {
        if (cancelled) return
        setCatalog(toolCatalog)
        setSkills(skillRows)
        setSkillEnabled(
          Object.fromEntries(skillRows.map((s) => [s.skill_name, s.enabled])),
        )
      })
      .catch((error) => {
        if (cancelled) return
        setLoadError(getErrorMessage(error, 'Failed to load current settings.'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const stopPropagation = (event: MouseEvent<HTMLDivElement>) =>
    event.stopPropagation()

  const goToReview = () => {
    if (!catalog) return
    const preset = PRESETS.find((p) => p.id === selectedPresetId) || PRESETS[2]
    const keys = resolvePresetDomainKeys(preset, catalog)
    setDomainEnabled(
      Object.fromEntries(catalog.domains.map((d) => [d.key, keys.has(d.key)])),
    )
    setStep('review')
  }

  const toggleDomain = (key: string) => {
    setDomainEnabled((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toggleSkill = (name: string) => {
    setSkillEnabled((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const handleConfirm = async () => {
    if (!catalog) return
    setSaving(true)
    setSaveError(null)
    try {
      await updateSettings({
        tool_domain_overrides: buildDomainOverrides(catalog, domainEnabled),
        // Per-tool overrides are out of scope for the wizard (domain
        // granularity only) — omitted, so any existing overrides an admin
        // set via the Tool Domains tab are left untouched.
      })
      if (skills.length > 0) {
        const names = Object.entries(skillEnabled)
          .filter(([, v]) => v)
          .map(([k]) => k)
        await updateSkillsAllowlist(names)
      }
      onSaved()
      onClose()
    } catch (error) {
      setSaveError(
        getErrorMessage(error, 'Failed to save setup wizard changes.'),
      )
    } finally {
      setSaving(false)
    }
  }

  const selectedPreset =
    PRESETS.find((p) => p.id === selectedPresetId) || PRESETS[2]

  return (
    <div className="assistant-settings-overlay" onClick={onClose}>
      <div
        className="assistant-settings-dialog asst-wizard-dialog"
        role="dialog"
        aria-label="Assistant guided setup"
        onClick={stopPropagation}
      >
        <div className="assistant-settings-header">
          <span>Guided setup</span>
          <button
            type="button"
            className="assistant-settings-close"
            onClick={onClose}
            aria-label="Close guided setup"
          >
            ×
          </button>
        </div>

        {loading ? (
          <div className="assistant-settings-status">Loading…</div>
        ) : loadError || !catalog ? (
          <div className="assistant-settings-status assistant-error">
            {loadError || 'Failed to load.'}
          </div>
        ) : (
          <div className="assistant-settings-body">
            {step === 'preset' && (
              <>
                <p className="assistant-settings-status">
                  What will you mainly use the assistant for?
                </p>
                <ul className="asst-wizard-preset-list">
                  {PRESETS.map((preset) => (
                    <li key={preset.id}>
                      <label className="asst-wizard-preset">
                        <input
                          type="radio"
                          name="assistant-setup-preset"
                          checked={selectedPresetId === preset.id}
                          onChange={() => setSelectedPresetId(preset.id)}
                        />
                        <span>
                          <strong>{preset.title}</strong>
                          <p className="asst-wizard-preset__description">
                            {preset.description}
                          </p>
                          {preset.note && (
                            <p className="asst-wizard-preset__note">
                              {preset.note}
                            </p>
                          )}
                        </span>
                      </label>
                    </li>
                  ))}
                </ul>
              </>
            )}

            {step === 'review' && (
              <>
                <p className="assistant-settings-status">
                  Review the tool domains and skills "{selectedPreset.title}"
                  will enable — everything below is still editable.
                </p>
                <ul className="asst-domain-list">
                  {catalog.domains.map((domain) => (
                    <li key={domain.key} className="asst-domain-row">
                      <div className="asst-domain-row__main">
                        <label className="asst-domain-row__checkbox">
                          <input
                            type="checkbox"
                            checked={!!domainEnabled[domain.key]}
                            onChange={() => toggleDomain(domain.key)}
                          />
                          <span className="asst-domain-row__label">
                            {domain.label}
                          </span>
                        </label>
                        <span className="asst-domain-row__count">
                          {domain.tool_count} tool
                          {domain.tool_count === 1 ? '' : 's'}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>

                {skills.length > 0 && (
                  <>
                    <p className="assistant-settings-status">Skills</p>
                    <ul className="asst-skill-list">
                      {skills.map((skill) => (
                        <li key={skill.skill_name} className="asst-skill-row">
                          <label>
                            <input
                              type="checkbox"
                              checked={!!skillEnabled[skill.skill_name]}
                              onChange={() => toggleSkill(skill.skill_name)}
                            />
                            <span>
                              {skill.display_name || skill.skill_name}
                            </span>
                          </label>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </>
            )}

            {step === 'confirm' && (
              <>
                <p className="assistant-settings-status">
                  Ready to save "{selectedPreset.title}"? This replaces the
                  assistant's tool-domain settings
                  {skills.length > 0 ? ' and skills allowlist' : ''} with the
                  selection reviewed on the previous step.
                </p>
                {saveError && (
                  <div className="assistant-settings-status assistant-error">
                    {saveError}
                  </div>
                )}
              </>
            )}
          </div>
        )}

        <div className="assistant-settings-footer">
          {step !== 'preset' && (
            <button
              type="button"
              className="assistant-settings-link-button"
              onClick={() => setStep(step === 'confirm' ? 'review' : 'preset')}
              disabled={saving}
            >
              Back
            </button>
          )}
          {step === 'preset' && (
            <button
              type="button"
              className="assistant-settings-save"
              onClick={goToReview}
              disabled={loading || !!loadError}
            >
              Next
            </button>
          )}
          {step === 'review' && (
            <button
              type="button"
              className="assistant-settings-save"
              onClick={() => setStep('confirm')}
            >
              Next
            </button>
          )}
          {step === 'confirm' && (
            <button
              type="button"
              className="assistant-settings-save"
              onClick={handleConfirm}
              disabled={saving}
            >
              {saving ? 'Saving…' : 'Save'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export default SetupWizard
