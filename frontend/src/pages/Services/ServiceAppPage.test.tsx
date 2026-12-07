import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { AppConfig } from '@/types/domain'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import ServiceAppPage from './ServiceAppPage'

const mockGetCommonBsComponents = vi.fn()
const mockGetCommonBsComponentStatus = vi.fn()
const mockGetCommonBsComponentDeploymentInfo = vi.fn()
const mockGetManagementComponents = vi.fn()
const mockGetComponentFiles = vi.fn()
const mockScanComponentImages = vi.fn()
const mockDiagnoseDumpTarget = vi.fn()

vi.mock('@/services/api', () => ({
  // ServiceAppPage
  getCommonBsComponents: (...a: unknown[]) => mockGetCommonBsComponents(...a),
  getCommonBsComponentStatus: (...a: unknown[]) =>
    mockGetCommonBsComponentStatus(...a),
  getCommonBsComponentDeploymentInfo: (...a: unknown[]) =>
    mockGetCommonBsComponentDeploymentInfo(...a),
  getCommonBsInstallationLogs: vi.fn(),
  getCommonBsPodLogs: vi.fn(),
  getCommonBsPodDescribe: vi.fn(),
  deleteCommonBsPod: vi.fn(),
  installCommonBsComponent: vi.fn(),
  uninstallCommonBsComponent: vi.fn(),
  getCommonBsComponentVariables: vi.fn().mockResolvedValue({ has_ui: false }),
  getCatalogHttpRoutes: vi.fn().mockResolvedValue({ routes: [] }),
  updateCommonBsMainUiRoute: vi.fn(),
  getManagementComponents: (...a: unknown[]) =>
    mockGetManagementComponents(...a),
  getComponentFiles: (...a: unknown[]) => mockGetComponentFiles(...a),
  scanComponentImages: (...a: unknown[]) => mockScanComponentImages(...a),
  getComponentFileContent: vi.fn(),
  updateComponentFile: vi.fn(),
  // InstallConfirmModal
  getDatabaseVariables: vi.fn(),
  getGatewayComponentVariables: vi.fn(),
  getComponentVariables: vi.fn(),
  getGatewayInfo: vi.fn(),
  // DumpRestoreModal
  getDumpableDatabases: vi.fn().mockResolvedValue([]),
  getDatabaseDumps: vi.fn().mockResolvedValue([]),
  createDatabaseDump: vi.fn(),
  deleteDatabaseDump: vi.fn(),
  downloadDatabaseDump: vi.fn(),
  importDatabaseDump: vi.fn(),
  restoreDatabaseDump: vi.fn(),
  diagnoseDumpTarget: (...a: unknown[]) => mockDiagnoseDumpTarget(...a),
}))

// Stubbed so this page test stays fast and needs no diagnose fixtures.
vi.mock('@/components/DumpTargetConfig/DumpTargetConfigPanel', () => ({
  default: (p: { dbName: string; variant?: string }) => (
    <div data-testid="dtc" data-db-name={p.dbName} data-variant={p.variant} />
  ),
}))

let mockIsAdmin = true
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => async () => true,
}))

function renderPage(config: Partial<AppConfig>) {
  return render(
    <FeaturesProvider
      config={{ backup_enabled: false, ...config } as AppConfig}
    >
      <MemoryRouter initialEntries={['/services/open-webui']}>
        <Routes>
          <Route path="/services/:componentName" element={<ServiceAppPage />} />
        </Routes>
      </MemoryRouter>
    </FeaturesProvider>,
  )
}

/**
 * This vitest/jsdom setup does not expose `localStorage` (the same gap that
 * currently breaks `contexts/ThemeContext.test.tsx`), and ServiceAppPage still
 * reads the legacy `weaverai_role` key at render time. Stub it locally rather
 * than touching shared test setup.
 */
function stubLocalStorage() {
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, String(v)),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
    key: () => null,
    length: 0,
  })
}

describe('ServiceAppPage dump surface', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    stubLocalStorage()
    // 5s pods refresh + 3s status refresh.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockIsAdmin = true
    mockGetCommonBsComponents.mockResolvedValue([
      { name: 'open-webui', status: 'installed', description: 'Chat UI' },
    ])
    mockGetCommonBsComponentStatus.mockResolvedValue({
      name: 'open-webui',
      category: 'chat',
      status: 'installed',
      description: 'Chat UI',
    })
    mockGetManagementComponents.mockResolvedValue([])
    mockGetComponentFiles.mockResolvedValue([])
    mockScanComponentImages.mockResolvedValue([])
    mockGetCommonBsComponentDeploymentInfo.mockResolvedValue({ pods: [] })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the Database card and the Dump / Restore button when installed and the flag is on', async () => {
    renderPage({ backup_enabled: true })

    const panel = await screen.findByTestId('dtc')
    expect(panel).toHaveAttribute('data-db-name', 'open-webui')
    expect(panel).toHaveAttribute('data-variant', 'card')
    expect(
      screen.getByRole('button', { name: /dump \/ restore/i }),
    ).toBeInTheDocument()
  })

  it('shows neither when the backup flag is off', async () => {
    renderPage({ backup_enabled: false })

    // Wait for the page to finish loading before asserting absence.
    await screen.findByRole('heading', { name: 'Control' })
    expect(screen.queryByTestId('dtc')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /dump \/ restore/i }),
    ).not.toBeInTheDocument()
    expect(mockDiagnoseDumpTarget).not.toHaveBeenCalled()
  })

  it('shows neither while the app is not installed', async () => {
    mockGetCommonBsComponents.mockResolvedValue([
      { name: 'open-webui', status: 'not_installed' },
    ])
    mockGetCommonBsComponentStatus.mockResolvedValue({
      name: 'open-webui',
      status: 'not_installed',
    })
    renderPage({ backup_enabled: true })

    await screen.findByRole('heading', { name: 'Control' })
    expect(screen.queryByTestId('dtc')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /dump \/ restore/i }),
    ).not.toBeInTheDocument()
  })

  it('loads one component by name instead of scanning the whole catalog', async () => {
    renderPage({ backup_enabled: false })

    await screen.findByRole('heading', { name: 'Control' })
    expect(mockGetCommonBsComponentStatus).toHaveBeenCalledWith('open-webui')
    expect(mockGetCommonBsComponents).not.toHaveBeenCalled()
    expect(mockGetManagementComponents).not.toHaveBeenCalled()
  })

  it('renders as soon as status arrives, without waiting for pods, images or files', async () => {
    const never = new Promise(() => {})
    mockGetCommonBsComponentDeploymentInfo.mockReturnValue(never)
    mockScanComponentImages.mockReturnValue(never)
    mockGetComponentFiles.mockReturnValue(never)
    renderPage({ backup_enabled: false })

    expect(
      await screen.findByRole('heading', { name: 'Control' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Loading app page...')).not.toBeInTheDocument()
    // Pending sections show a placeholder, not a misleading empty state.
    expect(screen.getByText('Loading pods...')).toBeInTheDocument()
    expect(screen.queryByText('No pods found.')).not.toBeInTheDocument()
    expect(screen.getByText('Scanning images...')).toBeInTheDocument()
  })

  it('loads images and files with a valid component type and the component name', async () => {
    renderPage({ backup_enabled: false })

    await screen.findByRole('heading', { name: 'Control' })
    await vi.waitFor(() => expect(mockScanComponentImages).toHaveBeenCalled())
    expect(mockScanComponentImages).toHaveBeenCalledWith(
      'component',
      'open-webui',
    )
    expect(mockGetComponentFiles).toHaveBeenCalledWith(
      'component',
      'open-webui',
    )
  })
})
