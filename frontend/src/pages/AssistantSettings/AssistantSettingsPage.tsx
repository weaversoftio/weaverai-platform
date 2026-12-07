import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import GeneralTab from './GeneralTab'
import ToolDomainsTab from './ToolDomainsTab'
import SkillsTab from './SkillsTab'
import TasksTab from './TasksTab'
import N8nTab from './N8nTab'
import SetupWizard from './SetupWizard'
import { isReadOnlyRole } from '../../auth/roles'
import '../Cluster/Page.css'
import './AssistantSettingsPage.css'

type TabId = 'general' | 'domains' | 'skills' | 'tasks' | 'n8n'

/** Admin-only Platform Assistant settings, reached via the gear icon in
 * `AssistantPanel.tsx`. Follows `pages/Management`'s tab-shell structure and
 * its client-side admin gate (the backend already 403s non-admins
 * regardless — this just matches the existing UX convention of not showing
 * the page to a viewer). */
const AssistantSettingsPage = () => {
  const navigate = useNavigate()
  const [activeTab, setActiveTab] = useState<TabId>('general')
  const [wizardOpen, setWizardOpen] = useState(false)
  // Bumped after the wizard saves, to force the active tab's data-fetching
  // effect to re-run and pick up the wizard's changes.
  const [refreshKey, setRefreshKey] = useState(0)
  const isViewer = isReadOnlyRole(localStorage.getItem('weaverai_role'))

  if (isViewer) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Assistant Settings</h1>
          <p className="page-description">
            Read-only mode: ask an admin for access.
          </p>
        </div>
      </div>
    )
  }

  const TABS: { id: TabId; label: string }[] = [
    { id: 'general', label: 'General' },
    { id: 'domains', label: 'Tool Domains' },
    { id: 'skills', label: 'Skills' },
    { id: 'tasks', label: 'Tasks' },
    { id: 'n8n', label: 'n8n' },
  ]

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div className="page-header-title-row">
          <h1>Assistant Settings</h1>
        </div>
        <p className="page-description">
          Configure the Platform Assistant's model, which tools it may call, and
          which Agent Skills it can read.
        </p>
      </div>

      <div className="asst-page-toolbar">
        <div className="mgmt-sub-tabs">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              className={`mgmt-sub-tab${activeTab === tab.id ? ' active' : ''}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <div className="asst-page-toolbar__actions">
          <button
            type="button"
            className="assistant-settings-link-button"
            onClick={() => setWizardOpen(true)}
          >
            Guided setup
          </button>
          <button
            type="button"
            className="assistant-settings-link-button"
            onClick={() => navigate(-1)}
          >
            Close
          </button>
        </div>
      </div>

      <div className="mgmt-content">
        {activeTab === 'general' && <GeneralTab />}
        {activeTab === 'domains' && (
          <ToolDomainsTab key={`domains-${refreshKey}`} />
        )}
        {activeTab === 'skills' && <SkillsTab key={`skills-${refreshKey}`} />}
        {activeTab === 'tasks' && <TasksTab key={`tasks-${refreshKey}`} />}
        {activeTab === 'n8n' && <N8nTab key={`n8n-${refreshKey}`} />}
      </div>

      {wizardOpen && (
        <SetupWizard
          onClose={() => setWizardOpen(false)}
          onSaved={() => setRefreshKey((k) => k + 1)}
        />
      )}
    </div>
  )
}

export default AssistantSettingsPage
