import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { AppConfig } from '@/types/domain'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import BackupsOverview from './Overview'

const mockGetBackupCapabilities = vi.fn()
const mockGetBackups = vi.fn()
const mockGetRestores = vi.fn()
const mockGetBackupSchedules = vi.fn()
const mockGetBackupTargets = vi.fn()
const mockGetCommonBsComponents = vi.fn()
const mockGetDatabases = vi.fn()
const mockGetInferenceDeployments = vi.fn()
const mockCreateBackup = vi.fn()

const mockGetDumpableDatabases = vi.fn()
const mockGetDatabaseDumps = vi.fn()
const mockGetDatabaseDumpRestores = vi.fn()
const mockCreateDatabaseDump = vi.fn()

vi.mock('@/services/api', () => ({
  getBackupCapabilities: (...a: unknown[]) => mockGetBackupCapabilities(...a),
  installVelero: vi.fn(),
  getBackups: (...a: unknown[]) => mockGetBackups(...a),
  createBackup: (...a: unknown[]) => mockCreateBackup(...a),
  deleteBackup: vi.fn(),
  downloadBackup: vi.fn(),
  importBackup: vi.fn(),
  getRestores: (...a: unknown[]) => mockGetRestores(...a),
  createRestore: vi.fn(),
  getBackupSchedules: (...a: unknown[]) => mockGetBackupSchedules(...a),
  createBackupSchedule: vi.fn(),
  deleteBackupSchedule: vi.fn(),
  getBackupTargets: (...a: unknown[]) => mockGetBackupTargets(...a),
  createBackupTarget: vi.fn(),
  updateBackupTarget: vi.fn(),
  deleteBackupTarget: vi.fn(),
  getCommonBsComponents: (...a: unknown[]) => mockGetCommonBsComponents(...a),
  getDatabases: (...a: unknown[]) => mockGetDatabases(...a),
  getInferenceDeployments: (...a: unknown[]) =>
    mockGetInferenceDeployments(...a),
  getDumpableDatabases: (...a: unknown[]) => mockGetDumpableDatabases(...a),
  getDatabaseDumps: (...a: unknown[]) => mockGetDatabaseDumps(...a),
  createDatabaseDump: (...a: unknown[]) => mockCreateDatabaseDump(...a),
  deleteDatabaseDump: vi.fn(),
  downloadDatabaseDump: vi.fn(),
  importDatabaseDump: vi.fn(),
  restoreDatabaseDump: vi.fn(),
  getDatabaseDumpRestores: (...a: unknown[]) =>
    mockGetDatabaseDumpRestores(...a),
}))

// The panel owns its own data; page tests only care about what it is aimed at.
vi.mock('@/components/DumpTargetConfig/DumpTargetConfigPanel', () => ({
  default: (p: { dbName: string; method?: string }) => (
    <div data-testid="dtc" data-db-name={p.dbName} data-method={p.method} />
  ),
}))

vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: true, isViewer: false }),
}))

vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => async () => true,
}))

const DUMPABLE = [
  {
    db_name: 'open-webui',
    method: 'db',
    engine: 'sqlite',
    namespace: 'platform',
    label: 'open-webui (db)',
  },
  {
    db_name: 'gitea',
    method: 'db',
    engine: 'postgres',
    namespace: 'platform',
    label: 'gitea (db)',
  },
]

const LONG_ERROR = [
  "No pod found for 'open-webui' in platform",
  'release=open-webui (source: fallback — no RELEASE_NAME install variable)',
  'selector=app.kubernetes.io/instance=open-webui',
  'helm releases in namespace: open-webui-app (3 pods), qdrant (1 pod)',
].join('\n')

const failedDump = {
  id: 7,
  db_name: 'open-webui',
  method: 'db',
  engine: 'sqlite',
  status: 'failed',
  error: LONG_ERROR,
  created_at: '2026-08-12T10:00:00Z',
}

const appBackup = {
  id: 3,
  app_name: 'gitea',
  velero_backup_name: 'gitea-20260812',
  mode: 'fs',
  status: 'completed',
  size_bytes: 1048576,
  started_at: '2026-08-11T10:00:00Z',
}

function renderPage(config: Partial<AppConfig> = {}) {
  return render(
    <FeaturesProvider config={{ backup_enabled: true, ...config } as AppConfig}>
      <MemoryRouter>
        <BackupsOverview />
      </MemoryRouter>
    </FeaturesProvider>,
  )
}

describe('BackupsOverview', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockGetBackupCapabilities.mockResolvedValue({
      velero_installed: true,
      csi_available: false,
      s3_ready: true,
    })
    mockGetBackups.mockResolvedValue([])
    mockGetRestores.mockResolvedValue([])
    mockGetBackupSchedules.mockResolvedValue([])
    mockGetBackupTargets.mockResolvedValue([])
    mockGetCommonBsComponents.mockResolvedValue([])
    mockGetDatabases.mockResolvedValue([])
    mockGetInferenceDeployments.mockResolvedValue([])
    mockGetDumpableDatabases.mockResolvedValue(DUMPABLE)
    mockGetDatabaseDumps.mockResolvedValue([])
    mockGetDatabaseDumpRestores.mockResolvedValue([])
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('lists both App Backups and Database Dumps together in one history table', async () => {
    mockGetBackups.mockResolvedValue([appBackup])
    mockGetDatabaseDumps.mockResolvedValue([failedDump])
    renderPage()

    expect(await screen.findByText('gitea')).toBeInTheDocument()
    expect(screen.getByText('App Backup')).toBeInTheDocument()
    expect(screen.getByText('open-webui')).toBeInTheDocument()
    // "Database Dump" also appears as a create-panel <option>, so there are two.
    expect(screen.getAllByText('Database Dump').length).toBeGreaterThanOrEqual(
      2,
    )
  })

  it('switches the create form between App Backup and Database Dump kinds', async () => {
    renderPage()
    await screen.findByRole('button', { name: /backup now/i })

    const kindSelect = screen.getAllByRole('combobox')[0]
    fireEvent.change(kindSelect, { target: { value: 'db_dump' } })

    expect(
      screen.getByRole('button', { name: /dump now/i }),
    ).toBeInTheDocument()
    const panel = await screen.findByTestId('dtc')
    expect(panel).toHaveAttribute('data-db-name', 'open-webui')
  })

  it('makes a long dump error fully reachable instead of truncating it', async () => {
    mockGetDatabaseDumps.mockResolvedValue([failedDump])
    renderPage()

    const toggle = await screen.findByRole('button', {
      name: /show full error/i,
    })
    expect(
      screen.queryByText(/helm releases in namespace/i),
    ).not.toBeInTheDocument()

    fireEvent.click(toggle)

    expect(screen.getByText(/helm releases in namespace/i)).toBeInTheDocument()
  })

  it('retargets the config panel and switches kind from a failed dump row via Diagnose', async () => {
    mockGetDatabaseDumps.mockResolvedValue([
      { ...failedDump, db_name: 'gitea', method: 'db' },
    ])
    renderPage()

    const diagnose = await screen.findByRole('button', { name: /diagnose/i })
    fireEvent.click(diagnose)

    expect(await screen.findByTestId('dtc')).toHaveAttribute(
      'data-db-name',
      'gitea',
    )
    expect(
      screen.getByRole('button', { name: /dump now/i }),
    ).toBeInTheDocument()
  })

  it('still renders the page and reports the failure when dump history fails', async () => {
    mockGetDatabaseDumps.mockRejectedValue(new Error('dump history exploded'))
    renderPage()

    expect(await screen.findByText('dump history exploded')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /backup now/i }),
    ).toBeInTheDocument()
  })

  it('stops polling after three consecutive failures', async () => {
    mockGetBackups.mockResolvedValue([{ ...appBackup, status: 'running' }])
    renderPage()
    await screen.findByText('gitea')

    mockGetBackups.mockRejectedValue(new Error('gone'))
    for (let i = 0; i < 3; i += 1) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000)
      })
    }

    expect(
      await screen.findByText(/Stopped refreshing automatically/i),
    ).toBeInTheDocument()
    const calls = mockGetBackups.mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000)
    })
    expect(mockGetBackups.mock.calls.length).toBe(calls)
  })
})
