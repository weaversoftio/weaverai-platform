import { useEffect, useMemo, useState } from 'react'
import { getSkillsAllowlist, updateSkillsAllowlist } from '@/services/api'
import type { AssistantSkillEnablement } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'

const SkillsTab = () => {
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [skills, setSkills] = useState<AssistantSkillEnablement[]>([])
  const [enabled, setEnabled] = useState<Record<string, boolean>>({})
  const [search, setSearch] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let cancelled = false
    getSkillsAllowlist()
      .then((rows) => {
        if (cancelled) return
        setSkills(rows)
        setEnabled(
          Object.fromEntries(rows.map((row) => [row.skill_name, row.enabled])),
        )
      })
      .catch((error) => {
        if (cancelled) return
        setLoadError(getErrorMessage(error, 'Failed to load skills.'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const toggleSkill = (name: string) => {
    setEnabled((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return skills
    return skills.filter(
      (s) =>
        s.skill_name.toLowerCase().includes(q) ||
        (s.display_name || '').toLowerCase().includes(q) ||
        (s.description || '').toLowerCase().includes(q),
    )
  }, [skills, search])

  const handleSave = async () => {
    setSaving(true)
    setSaveError(null)
    try {
      const names = Object.entries(enabled)
        .filter(([, v]) => v)
        .map(([k]) => k)
      const updated = await updateSkillsAllowlist(names)
      setSkills(updated)
      setEnabled(
        Object.fromEntries(updated.map((row) => [row.skill_name, row.enabled])),
      )
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (error) {
      setSaveError(getErrorMessage(error, 'Failed to save skills allowlist.'))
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

  if (skills.length === 0) {
    return (
      <div className="assistant-settings-status">
        Agent Skills isn't enabled on this platform (or no skills have been
        catalogued yet), so there's nothing to allowlist here. Once skills are
        available, an admin can pick which ones the assistant may read from this
        tab.
      </div>
    )
  }

  return (
    <div className="assistant-settings-body">
      <p className="assistant-settings-status">
        Skills enabled here become readable by the assistant (list/get/read file
        contents) — it still cannot create, edit, or delete skills.
      </p>

      <input
        type="text"
        placeholder="Search skills…"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />

      <ul className="asst-skill-list">
        {filtered.map((skill) => (
          <li key={skill.skill_name} className="asst-skill-row">
            <label>
              <input
                type="checkbox"
                checked={!!enabled[skill.skill_name]}
                onChange={() => toggleSkill(skill.skill_name)}
              />
              <span className="asst-skill-row__name">
                {skill.display_name || skill.skill_name}
              </span>
            </label>
            {skill.description && (
              <p className="asst-skill-row__description">{skill.description}</p>
            )}
          </li>
        ))}
      </ul>

      {filtered.length === 0 && (
        <div className="assistant-settings-status">
          No skills match "{search}".
        </div>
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

export default SkillsTab
