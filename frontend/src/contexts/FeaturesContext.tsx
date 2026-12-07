import { createContext, useContext, type ReactNode } from 'react'
import type { AppConfig } from '@/types/domain'

interface FeaturesValue {
  backupEnabled: boolean
  skillsEnabled: boolean
  skillsMarketplaceEnabled: boolean
  appsSectionEnabled: boolean
  sidebarCollapseEnabled: boolean
  globalSearchEnabled: boolean
  contextualHelpEnabled: boolean
  assistantEnabled: boolean
  apppilotEnabled: boolean
  platformVersion: string | null
  /** Base URL of Vaultwarden; empty hides the Credentials button. */
  vaultwardenUrl: string
}

const FeaturesContext = createContext<FeaturesValue>({
  backupEnabled: false,
  skillsEnabled: false,
  skillsMarketplaceEnabled: false,
  appsSectionEnabled: false,
  sidebarCollapseEnabled: false,
  globalSearchEnabled: false,
  contextualHelpEnabled: false,
  assistantEnabled: false,
  apppilotEnabled: false,
  platformVersion: null,
  vaultwardenUrl: '',
})

export function FeaturesProvider({
  children,
  config,
}: {
  children: ReactNode
  config?: AppConfig | null
}) {
  const value: FeaturesValue = {
    backupEnabled: !!config?.backup_enabled,
    skillsEnabled: !!config?.skills_enabled,
    // The backend already ANDs this with skills_enabled, so it can never be
    // true while the section itself is hidden.
    skillsMarketplaceEnabled: !!config?.skills_marketplace_enabled,
    appsSectionEnabled: !!config?.apps_section_enabled,
    sidebarCollapseEnabled: !!config?.sidebar_collapse_enabled,
    globalSearchEnabled: !!config?.global_search_enabled,
    contextualHelpEnabled: !!config?.contextual_help_enabled,
    assistantEnabled: !!config?.assistant_enabled,
    apppilotEnabled: !!config?.apppilot_enabled,
    platformVersion: config?.platform_version || null,
    vaultwardenUrl: config?.vaultwarden_url || '',
  }
  return (
    <FeaturesContext.Provider value={value}>
      {children}
    </FeaturesContext.Provider>
  )
}

export function useFeatures(): FeaturesValue {
  return useContext(FeaturesContext)
}
