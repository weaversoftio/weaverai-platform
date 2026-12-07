import { describe, it, expect, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Sidebar from './Sidebar'
import { switchLanguage } from '@/i18n'

vi.mock('../../services/api', () => ({
  getGatewayComponentStatus: vi.fn().mockResolvedValue({ status: 'none' }),
  getGpuOperatorStatus: vi.fn().mockResolvedValue({ installed: false }),
}))
vi.mock('@/auth/AuthContext', () => ({ useAuth: () => ({ isAdmin: true }) }))
vi.mock('@/contexts/FeaturesContext', () => ({
  useFeatures: () => ({
    skillsEnabled: true,
    skillsMarketplaceEnabled: true,
    appsSectionEnabled: true,
    globalSearchEnabled: false,
  }),
}))
vi.mock('@/contexts/ServingOpsContext', () => ({
  useServingOps: () => null,
}))
vi.mock('@/contexts/CatalogDataContext', () => {
  // Stable references: the sidebar has an effect keyed on `categories`.
  const value = {
    categories: [],
    componentsWithUI: [],
    categoriesLoaded: true,
    componentsLoaded: true,
  }
  return { useCatalogData: () => value }
})
vi.mock('@/v2/uiBase', () => ({ currentUiVersion: () => 'v1' }))

const renderSidebar = () =>
  render(
    <MemoryRouter initialEntries={['/cluster/overview']}>
      <Sidebar onToggleCollapse={() => {}} />
    </MemoryRouter>,
  )

describe('Sidebar i18n', () => {
  it('renders the sidebar labels in English by default and in Hebrew after switching', async () => {
    renderSidebar()
    expect(
      screen.getByRole('button', { name: /collapse sidebar/i }),
    ).toBeInTheDocument()
    await act(async () => {
      await switchLanguage('he')
    })
    expect(
      screen.getByRole('button', { name: 'כיווץ סרגל הצד' }),
    ).toBeInTheDocument()
    expect(
      screen.getByPlaceholderText('חיפוש אפליקציות...'),
    ).toBeInTheDocument()
    expect(screen.getByText('הגשת מודלים')).toBeInTheDocument()
  })
})
