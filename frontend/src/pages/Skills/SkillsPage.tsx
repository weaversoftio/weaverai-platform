import { useCallback, useEffect, useState } from 'react'
import { Navigate, useNavigate, useParams } from 'react-router-dom'
import type { SkillMarketplaceStatus, SkillPreview } from '@/types/domain'
import { getMarketplaceStatus } from '@/services/api'
import { useAuth } from '@/auth/AuthContext'
import { useFeatures } from '@/contexts/FeaturesContext'
import InstalledSkills from './InstalledSkills'
import MarketplaceBrowser from './MarketplaceBrowser'
import SkillSourcesPanel from './SkillSourcesPanel'
import UploadSkillModal from './UploadSkillModal'
import ImportSkillModal from './ImportSkillModal'
import '../Cluster/Page.css'
import '../Services/Services.css'
import './Skills.css'

const TABS = ['installed', 'marketplace', 'sources'] as const
type Tab = (typeof TABS)[number]

export default function SkillsPage() {
  const { tab } = useParams<{ tab: string }>()
  const navigate = useNavigate()
  const { isAdmin } = useAuth()
  const { skillsMarketplaceEnabled } = useFeatures()

  const [status, setStatus] = useState<SkillMarketplaceStatus | null>(null)
  const [uploading, setUploading] = useState(false)
  const [preview, setPreview] = useState<SkillPreview | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  const refreshStatus = useCallback(() => {
    if (!skillsMarketplaceEnabled) {
      setStatus({ enabled: false, online: false, sources_count: 0, last_error: null })
      return
    }
    getMarketplaceStatus()
      .then(setStatus)
      // A failed status probe is itself an offline signal, not an error worth
      // showing: the tabs still need to render.
      .catch(() =>
        setStatus({ enabled: true, online: false, sources_count: 0, last_error: null }),
      )
  }, [skillsMarketplaceEnabled])

  useEffect(() => {
    refreshStatus()
  }, [refreshStatus])

  if (!tab || !TABS.includes(tab as Tab)) {
    return <Navigate to="/skills/installed" replace />
  }
  const active = tab as Tab
  if (active === 'marketplace' && !skillsMarketplaceEnabled) {
    return <Navigate to="/skills/installed" replace />
  }
  if (active === 'sources' && !isAdmin) {
    return <Navigate to="/skills/installed" replace />
  }

  const onImported = (name: string) => {
    setPreview(null)
    setUploading(false)
    setReloadKey((k) => k + 1)
    navigate(`/skills/installed/${encodeURIComponent(name)}`)
  }

  return (
    <div className="page-container overview-with-spacing skills-page">
      <div className="page-header">
        <div className="page-header-title-row skills-header-row">
          <div>
            <h1>Skills</h1>
            <p className="page-description">
              Agent Skills are reusable procedures — a SKILL.md plus optional scripts and
              references — that agents load on demand. Attach one to Open WebUI and it
              becomes available there without a redeploy.
            </p>
          </div>
          {isAdmin && active === 'installed' && (
            <button type="button" className="primary-button" onClick={() => setUploading(true)}>
              + Upload skill
            </button>
          )}
        </div>
      </div>

      <div className="page-content components-content">
        <div className="skills-tab-bar" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={active === 'installed'}
            className={`skills-tab${active === 'installed' ? ' active' : ''}`}
            onClick={() => navigate('/skills/installed')}
          >
            Installed
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={active === 'marketplace'}
            aria-disabled={!skillsMarketplaceEnabled}
            disabled={!skillsMarketplaceEnabled}
            title={
              skillsMarketplaceEnabled
                ? undefined
                : 'The marketplace is disabled in this deployment'
            }
            className={`skills-tab${active === 'marketplace' ? ' active' : ''}`}
            onClick={() => navigate('/skills/marketplace')}
          >
            Marketplace
          </button>
          {isAdmin && (
            <button
              type="button"
              role="tab"
              aria-selected={active === 'sources'}
              className={`skills-tab${active === 'sources' ? ' active' : ''}`}
              onClick={() => navigate('/skills/sources')}
            >
              Sources
              {status && status.sources_count > 0 && (
                <span className="skills-tab-count">{status.sources_count}</span>
              )}
            </button>
          )}
        </div>

        {active === 'installed' && (
          <InstalledSkills onUpload={() => setUploading(true)} reloadKey={reloadKey} />
        )}
        {active === 'marketplace' && (
          <MarketplaceBrowser
            status={status}
            onStaged={setPreview}
            onManageSources={() => navigate('/skills/sources')}
            onRefreshStatus={refreshStatus}
          />
        )}
        {active === 'sources' && <SkillSourcesPanel />}
      </div>

      {uploading && !preview && (
        <UploadSkillModal onClose={() => setUploading(false)} onStaged={setPreview} />
      )}
      {preview && (
        <ImportSkillModal
          preview={preview}
          onClose={() => {
            setPreview(null)
            setUploading(false)
          }}
          onImported={onImported}
        />
      )}
    </div>
  )
}
