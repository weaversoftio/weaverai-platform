import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import type {
  SkillDetail as SkillDetailType,
  SkillFileEntry,
  SkillVersionItem,
} from '@/types/domain'
import {
  deleteSkill,
  deleteSkillVersion,
  getSkill,
  getSkillFile,
  getSkillTree,
  getSkillVersions,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { useAuth } from '@/auth/AuthContext'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import SkillMarkdown from './SkillMarkdown'
import SkillFileTree from './SkillFileTree'
import AttachSkillPanel from './AttachSkillPanel'
import '../Cluster/Page.css'
import '../Services/Services.css'
import './Skills.css'
import './SkillDetail.css'

const TABS = ['overview', 'files', 'attachments', 'versions'] as const
type Tab = (typeof TABS)[number]

export default function SkillDetail() {
  const { skillName = '' } = useParams<{ skillName: string }>()
  const navigate = useNavigate()
  const { isAdmin } = useAuth()
  const confirm = useConfirm()

  const [tab, setTab] = useState<Tab>('overview')
  const [skill, setSkill] = useState<SkillDetailType | null>(null)
  const [versions, setVersions] = useState<SkillVersionItem[]>([])
  const [files, setFiles] = useState<SkillFileEntry[]>([])
  const [skillMd, setSkillMd] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [detail, vers, tree] = await Promise.all([
        getSkill(skillName),
        getSkillVersions(skillName),
        getSkillTree(skillName),
      ])
      setSkill(detail)
      setVersions(vers)
      setFiles(tree)
      const md = await getSkillFile(skillName, 'SKILL.md')
      setSkillMd(md.content)
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load that skill'))
    } finally {
      setLoading(false)
    }
  }, [skillName])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') navigate('/skills/installed')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate])

  const removeSkill = async () => {
    if (!skill) return
    const ok = await confirm({
      title: `Delete ${skill.name}?`,
      message:
        skill.attached_count > 0
          ? `It is attached to ${skill.attached_count} Open WebUI instance(s) — detach it first.`
          : 'All versions and their files are removed. This cannot be undone.',
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    setBusy(true)
    try {
      await deleteSkill(skill.name)
      navigate('/skills/installed')
    } catch (err) {
      setError(getErrorMessage(err, 'Could not delete that skill'))
      setBusy(false)
    }
  }

  const removeVersion = async (version: string) => {
    if (!skill) return
    const ok = await confirm({
      title: `Delete ${skill.name} v${version}?`,
      message: 'That version and its files are removed. This cannot be undone.',
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    setBusy(true)
    try {
      await deleteSkillVersion(skill.name, version)
      await load()
    } catch (err) {
      setError(getErrorMessage(err, 'Could not delete that version'))
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-content">Loading skill…</div>
      </div>
    )
  }

  if (error && !skill) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-content">
          <button type="button" className="link-button" onClick={() => navigate('/skills/installed')}>
            ← Skills
          </button>
          <div className="error-banner">{error}</div>
        </div>
      </div>
    )
  }

  if (!skill) return null

  return (
    <div className="page-container overview-with-spacing skills-page">
      <div className="page-header">
        <button
          type="button"
          className="link-button skills-back-link"
          onClick={() => navigate('/skills/installed')}
        >
          ← Skills
        </button>
        <div className="page-header-title-row skills-header-row">
          <div>
            <h1>{skill.display_name || skill.name}</h1>
            <p className="page-description">{skill.description}</p>
            <div className="skills-card-meta">
              <span className="skills-version-mono">v{skill.latest_version}</span>
              <span className={`skills-badge source-${skill.source_type}`}>
                {skill.source_type === 'seed' ? 'bundled' : skill.source_type}
              </span>
              {skill.attached_count > 0 && (
                <span className="skills-badge attached">
                  attached ×{skill.attached_count}
                </span>
              )}
              {(skill.tags || []).map((t) => (
                <span key={t} className="skills-badge">
                  {t}
                </span>
              ))}
            </div>
          </div>
          {isAdmin && (
            <button
              type="button"
              className="danger-button"
              onClick={() => void removeSkill()}
              disabled={busy}
            >
              Delete skill
            </button>
          )}
        </div>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-banner">{error}</div>}

        <div className="skills-tab-bar" role="tablist">
          {TABS.map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              className={`skills-tab${tab === t ? ' active' : ''}`}
              onClick={() => setTab(t)}
            >
              {t[0].toUpperCase() + t.slice(1)}
              {t === 'versions' && versions.length > 0 && (
                <span className="skills-tab-count">{versions.length}</span>
              )}
            </button>
          ))}
        </div>

        {tab === 'overview' && (
          <div className="skills-overview">
            {skill.source_repo_url && (
              <p className="empty-state-hint">
                Imported from {skill.source_repo_url} ({skill.source_ref}
                {skill.source_path ? ` · ${skill.source_path}` : ''})
              </p>
            )}
            <SkillMarkdown source={skillMd} />
          </div>
        )}

        {tab === 'files' && (
          <SkillFileTree skillName={skill.name} version={skill.latest_version} files={files} />
        )}

        {tab === 'attachments' && <AttachSkillPanel skill={skill} onChanged={() => void load()} />}

        {tab === 'versions' && (
          <ul className="skills-versions-list">
            {versions.map((v) => (
              <li key={v.version}>
                <code>v{v.version}</code>
                <span className="skills-version-mono">
                  {v.published_at ? new Date(v.published_at).toLocaleString() : '—'}
                  {v.published_by ? ` · ${v.published_by}` : ''}
                </span>
                <span className="skills-badge">{v.file_count} files</span>
                {isAdmin && versions.length > 1 && (
                  <button
                    type="button"
                    className="link-button danger"
                    disabled={busy}
                    onClick={() => void removeVersion(v.version)}
                  >
                    Delete
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}
