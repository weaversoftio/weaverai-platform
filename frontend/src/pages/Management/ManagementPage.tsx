import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import ComponentsFiles from './ComponentsFiles'
import ComponentsImages from './ComponentsImages'
import BackupsOverview from '../Backups/Overview'
import AppConfigs from '../Backups/AppConfigs'
import ManagementAppsBundle from './ManagementAppsBundle'
import ManagementRegistries from './ManagementRegistries'
import ManagementUsers from './ManagementUsers'
import ManagementPlatformSettings from './ManagementPlatformSettings'
import ManagementStorage from './ManagementStorage'
import ManagementFeedback from './ManagementFeedback'
import ManagementSecurity from './ManagementSecurity'
import ClusterManagement from '../Cluster/Management'
import { useFeatures } from '../../contexts/FeaturesContext'
import { isReadOnlyRole } from '../../auth/roles'
import '../Cluster/Page.css'
import './ManagementPage.css'

const ManagementPage = () => {
  const { backupEnabled } = useFeatures()
  const [searchParams, setSearchParams] = useSearchParams()
  const tabFromUrl = (searchParams.get('tab') || '').trim()
  const [activeSubTab, setActiveSubTab] = useState<string>(
    tabFromUrl || 'cluster',
  )
  const isViewer = isReadOnlyRole(localStorage.getItem('weaverai_role'))

  useEffect(() => {
    if (tabFromUrl && tabFromUrl !== activeSubTab) {
      setActiveSubTab(tabFromUrl)
    }
  }, [tabFromUrl, activeSubTab])

  // Viewer: read-only stub.
  if (isViewer) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Management</h1>
          <p className="page-description">
            Read-only mode: ask an admin for access.
          </p>
        </div>
      </div>
    )
  }

  const SUB_TABS = [
    { id: 'cluster', label: 'Cluster' },
    { id: 'apps-bundle', label: 'Apps bundle' },
    { id: 'registries', label: 'Registries' },
    { id: 'users', label: 'Users & Roles' },
    { id: 'platform', label: 'Platform' },
    { id: 'files', label: 'Files' },
    { id: 'images', label: 'Images' },
    { id: 'security', label: 'Security' },
    { id: 'storage', label: 'Storage' },
    // id stays 'feedback' so existing ?tab=feedback links keep working
    { id: 'feedback', label: 'Inbox' },
    ...(backupEnabled
      ? [
          { id: 'backups', label: 'Backups' },
          { id: 'app-configs', label: 'App Configs' },
        ]
      : []),
  ]

  const selectTab = (id: string) => {
    setActiveSubTab(id)
    setSearchParams(id === 'cluster' ? {} : { tab: id }, { replace: true })
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Management</h1>
        <p className="page-description">
          Manage platform components, files, and container images.
        </p>
      </div>

      <div className="mgmt-sub-tabs">
        {SUB_TABS.map((tab) => (
          <button
            key={tab.id}
            className={`mgmt-sub-tab${activeSubTab === tab.id ? ' active' : ''}`}
            onClick={() => selectTab(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="mgmt-content">
        {activeSubTab === 'cluster' && <ClusterManagement embedded />}
        {activeSubTab === 'apps-bundle' && <ManagementAppsBundle />}
        {activeSubTab === 'registries' && <ManagementRegistries />}
        {activeSubTab === 'users' && <ManagementUsers />}
        {activeSubTab === 'platform' && <ManagementPlatformSettings />}
        {activeSubTab === 'files' && <ComponentsFiles />}
        {activeSubTab === 'images' && <ComponentsImages />}
        {activeSubTab === 'security' && <ManagementSecurity />}
        {activeSubTab === 'storage' && <ManagementStorage />}
        {activeSubTab === 'feedback' && <ManagementFeedback />}
        {activeSubTab === 'backups' && <BackupsOverview embedded />}
        {activeSubTab === 'app-configs' && <AppConfigs embedded />}
      </div>
    </div>
  )
}

export default ManagementPage
