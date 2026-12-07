import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { AppConfig } from '@/types/domain'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import SkillsPage from './SkillsPage'

const mockGetMarketplaceStatus = vi.fn()
const mockListSkills = vi.fn()
const mockListSkillSources = vi.fn()

vi.mock('@/services/api', () => ({
  getMarketplaceStatus: (...a: unknown[]) => mockGetMarketplaceStatus(...a),
  listSkills: (...a: unknown[]) => mockListSkills(...a),
  listSkillSources: (...a: unknown[]) => mockListSkillSources(...a),
  browseSkillSource: vi.fn(),
  previewMarketplaceSkill: vi.fn(),
  createSkillSource: vi.fn(),
  updateSkillSource: vi.fn(),
  deleteSkillSource: vi.fn(),
  previewSkillUpload: vi.fn(),
  importSkill: vi.fn(),
}))

let mockIsAdmin = true
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => async () => true,
}))

function renderAt(path: string, config: Partial<AppConfig>) {
  return render(
    <FeaturesProvider config={{ backup_enabled: false, ...config } as AppConfig}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/skills/:tab" element={<SkillsPage />} />
          <Route path="/skills/installed/:skillName" element={<div>detail</div>} />
        </Routes>
      </MemoryRouter>
    </FeaturesProvider>,
  )
}

describe('SkillsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockIsAdmin = true
    mockListSkills.mockResolvedValue([])
    mockListSkillSources.mockResolvedValue([])
    mockGetMarketplaceStatus.mockResolvedValue({
      enabled: true,
      online: true,
      sources_count: 1,
      last_error: null,
    })
  })

  it('disables the Marketplace tab when the deployment has it switched off', async () => {
    renderAt('/skills/installed', { skills_enabled: true, skills_marketplace_enabled: false })

    const tab = await screen.findByRole('tab', { name: /marketplace/i })
    expect(tab).toBeDisabled()
    // No probe should be attempted: air-gapped installs must not block on it.
    expect(mockGetMarketplaceStatus).not.toHaveBeenCalled()
  })

  it('enables the Marketplace tab when the deployment allows it', async () => {
    renderAt('/skills/installed', { skills_enabled: true, skills_marketplace_enabled: true })

    const tab = await screen.findByRole('tab', { name: /marketplace/i })
    expect(tab).not.toBeDisabled()
    await waitFor(() => expect(mockGetMarketplaceStatus).toHaveBeenCalled())
  })

  it('redirects away from the marketplace tab when it is disabled', async () => {
    renderAt('/skills/marketplace', { skills_enabled: true, skills_marketplace_enabled: false })

    // Redirected to Installed, which renders its own empty state.
    expect(await screen.findByText(/no skills installed/i)).toBeInTheDocument()
  })

  it('hides the Sources tab and the upload button from viewers', async () => {
    mockIsAdmin = false
    renderAt('/skills/installed', { skills_enabled: true, skills_marketplace_enabled: true })

    await screen.findByRole('tab', { name: /installed/i })
    expect(screen.queryByRole('tab', { name: /sources/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /upload skill/i })).not.toBeInTheDocument()
  })

  it('shows admins the upload button', async () => {
    renderAt('/skills/installed', { skills_enabled: true, skills_marketplace_enabled: true })
    expect(await screen.findByRole('button', { name: /upload skill/i })).toBeInTheDocument()
  })

  it('treats a failed status probe as offline rather than an error', async () => {
    mockGetMarketplaceStatus.mockRejectedValue(new Error('network down'))
    renderAt('/skills/installed', { skills_enabled: true, skills_marketplace_enabled: true })

    // The page still renders its tabs instead of blowing up.
    expect(await screen.findByRole('tab', { name: /installed/i })).toBeInTheDocument()
  })
})
