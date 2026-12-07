import { useCallback, useEffect, useState } from 'react'
import type { OwuiInstance, SkillAttachment, SkillDetail } from '@/types/domain'
import {
  attachSkill,
  detachSkill,
  getBridgeStatus,
  syncOwuiTool,
  upsertOwuiInstance,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { useAuth } from '@/auth/AuthContext'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'

/**
 * Attach/detach a skill per Open WebUI instance.
 *
 * Attaching writes one row — the tool pushed into Open WebUI reads the
 * allowlist live, so there is no redeploy and no restart to wait for.
 */
export default function AttachSkillPanel({
  skill,
  onChanged,
}: {
  skill: SkillDetail
  onChanged: () => void
}) {
  const { isAdmin } = useAuth()
  const confirm = useConfirm()
  const [instances, setInstances] = useState<OwuiInstance[]>([])
  const [owuiInstalled, setOwuiInstalled] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const [apiKeyFor, setApiKeyFor] = useState<number | null>(null)
  const [apiKey, setApiKey] = useState('')

  const attachedBy = new Map<number, SkillAttachment>(
    skill.attachments.map((a) => [a.instance_id, a]),
  )

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const status = await getBridgeStatus()
      setOwuiInstalled(status.owui_installed)
      setInstances(status.instances)
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load Open WebUI status'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const run = async (id: number, fn: () => Promise<unknown>) => {
    setBusyId(id)
    setError(null)
    try {
      await fn()
      await load()
      onChanged()
    } catch (err) {
      setError(getErrorMessage(err, 'That did not work'))
    } finally {
      setBusyId(null)
    }
  }

  const doDetach = async (inst: OwuiInstance) => {
    const ok = await confirm({
      title: `Detach ${skill.name} from ${inst.name}?`,
      message: 'It stops being offered to that workspace immediately. The skill stays installed.',
      confirmLabel: 'Detach',
      danger: true,
    })
    if (ok) await run(inst.id, () => detachSkill(inst.id, skill.name))
  }

  const saveKey = async (inst: OwuiInstance) => {
    await run(inst.id, async () => {
      await upsertOwuiInstance({ name: inst.name, api_key: apiKey.trim() })
      await syncOwuiTool(inst.id)
    })
    setApiKeyFor(null)
    setApiKey('')
  }

  if (loading) return <div className="skills-empty-state">Loading Open WebUI status…</div>

  if (!owuiInstalled && instances.length === 0) {
    return (
      <div className="skills-empty-state">
        <div className="skills-empty-icon">💬</div>
        <h3>Open WebUI is not installed</h3>
        <p>
          Skills are delivered to agents through Open WebUI. Install it from the chat
          category, then come back here to attach this skill.
        </p>
      </div>
    )
  }

  return (
    <>
      {error && <div className="error-banner">{error}</div>}

      {instances.length === 0 && (
        <div className="skills-empty-state">
          <div className="skills-empty-icon">🔑</div>
          <h3>Open WebUI is not connected yet</h3>
          <p>
            Register the instance with an Open WebUI API key (Settings → Account → API
            Keys) so the platform can install its skills tool.
          </p>
          {isAdmin && (
            <div className="skills-empty-actions">
              <button
                type="button"
                className="primary-button"
                onClick={() =>
                  void run(0, async () => {
                    await upsertOwuiInstance({ name: 'open-webui' })
                  })
                }
              >
                Register open-webui
              </button>
            </div>
          )}
        </div>
      )}

      <div className="skills-grid">
        {instances.map((inst) => {
          const attachment = attachedBy.get(inst.id)
          const busy = busyId === inst.id
          return (
            <div className="skills-card" key={inst.id}>
              <div className="skills-card-top">
                <span className="skills-card-logo" aria-hidden="true">
                  {inst.name.slice(0, 2)}
                </span>
                <span className="skills-card-title">{inst.name}</span>
              </div>

              <div className="skills-card-meta">
                <span className={`skills-badge${attachment ? ' attached' : ''}`}>
                  {attachment ? 'attached' : 'not attached'}
                </span>
                {attachment?.resolved_version && (
                  <span className="skills-version-mono">
                    serving v{attachment.resolved_version}
                    {attachment.pinned_version ? ' (pinned)' : ''}
                  </span>
                )}
                <span className={`skills-badge${inst.has_api_key ? '' : ' source-marketplace'}`}>
                  {inst.has_api_key ? 'key configured' : 'no API key'}
                </span>
                {inst.tool_synced_at && <span className="skills-badge">tool synced</span>}
              </div>

              {inst.last_error && <div className="error-banner">{inst.last_error}</div>}

              {apiKeyFor === inst.id ? (
                <div className="skills-form-row">
                  <label htmlFor={`key-${inst.id}`}>Open WebUI API key</label>
                  <input
                    id={`key-${inst.id}`}
                    type="password"
                    placeholder="sk-…"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                  />
                  <div className="skills-empty-actions">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => {
                        setApiKeyFor(null)
                        setApiKey('')
                      }}
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      className="primary-button"
                      disabled={!apiKey.trim() || busy}
                      onClick={() => void saveKey(inst)}
                    >
                      Save &amp; sync
                    </button>
                  </div>
                </div>
              ) : (
                isAdmin && (
                  <div className="skills-empty-actions">
                    {attachment ? (
                      <button
                        type="button"
                        className="danger-button"
                        disabled={busy}
                        onClick={() => void doDetach(inst)}
                      >
                        Detach
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="primary-button"
                        disabled={busy}
                        onClick={() => void run(inst.id, () => attachSkill(inst.id, skill.name))}
                      >
                        {busy ? 'Attaching…' : 'Attach'}
                      </button>
                    )}
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      onClick={() => setApiKeyFor(inst.id)}
                    >
                      {inst.has_api_key ? 'Replace key' : 'Set API key'}
                    </button>
                    {inst.has_api_key && (
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={busy}
                        onClick={() => void run(inst.id, () => syncOwuiTool(inst.id))}
                      >
                        Sync tool
                      </button>
                    )}
                  </div>
                )
              )}
            </div>
          )
        })}
      </div>
    </>
  )
}
