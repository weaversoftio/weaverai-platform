import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import type { AppConfig } from '@/types/domain'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import DumpRestoreModal from './DumpRestoreModal'

const mockGetDumpableDatabases = vi.fn()
const mockGetDatabaseDumps = vi.fn()

vi.mock('@/services/api', () => ({
  getDumpableDatabases: (...a: unknown[]) => mockGetDumpableDatabases(...a),
  getDatabaseDumps: (...a: unknown[]) => mockGetDatabaseDumps(...a),
  createDatabaseDump: vi.fn(),
  deleteDatabaseDump: vi.fn(),
  downloadDatabaseDump: vi.fn(),
  importDatabaseDump: vi.fn(),
  restoreDatabaseDump: vi.fn(),
}))

vi.mock('@/components/DumpTargetConfig/DumpTargetConfigPanel', () => ({
  default: (p: { dbName: string; variant?: string }) => (
    <div data-testid="dtc" data-db-name={p.dbName} data-variant={p.variant} />
  ),
}))

vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: true, isViewer: false }),
}))

vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => async () => true,
}))

const LONG_ERROR = [
  "No pod found for 'open-webui' in platform",
  'selector=app.kubernetes.io/instance=open-webui matched 0 pods',
  'helm releases in namespace: open-webui-app (3 pods)',
].join('\n')

function renderModal() {
  return render(
    <FeaturesProvider config={{ backup_enabled: true } as AppConfig}>
      <DumpRestoreModal open dbName="open-webui" onClose={() => {}} />
    </FeaturesProvider>,
  )
}

describe('DumpRestoreModal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockGetDumpableDatabases.mockResolvedValue([
      {
        db_name: 'open-webui',
        method: 'db',
        engine: 'sqlite',
        namespace: 'platform',
      },
    ])
    mockGetDatabaseDumps.mockResolvedValue([])
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it("renders a failed dump's error, which used to be invisible here", async () => {
    mockGetDatabaseDumps.mockResolvedValue([
      {
        id: 3,
        db_name: 'open-webui',
        engine: 'sqlite',
        status: 'failed',
        error: LONG_ERROR,
        created_at: '2026-08-12T10:00:00Z',
      },
    ])
    renderModal()

    // The bare red FAILED pill is no longer the only thing shown.
    expect(
      await screen.findByText(/No pod found for 'open-webui' in platform/),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /show full error/i }))
    expect(screen.getByText(/helm releases in namespace/)).toBeInTheDocument()
  })

  it('mounts the dump target config panel for the database', async () => {
    renderModal()
    const panel = await screen.findByTestId('dtc')
    expect(panel).toHaveAttribute('data-db-name', 'open-webui')
    expect(panel).toHaveAttribute('data-variant', 'inline')
  })

  it('surfaces a failed support probe instead of claiming dumps are unsupported', async () => {
    mockGetDumpableDatabases.mockRejectedValue(new Error('dumpable exploded'))
    renderModal()

    expect(await screen.findByText(/dumpable exploded/)).toBeInTheDocument()
    expect(
      screen.queryByText(/not supported for this database/i),
    ).not.toBeInTheDocument()
    // Body still renders, so the user can retry a dump.
    expect(
      screen.getByRole('button', { name: /dump now/i }),
    ).toBeInTheDocument()
  })

  it('stops polling after three consecutive failures', async () => {
    mockGetDatabaseDumps.mockResolvedValue([
      { id: 4, db_name: 'open-webui', engine: 'sqlite', status: 'running' },
    ])
    renderModal()
    await screen.findByTestId('dtc')

    mockGetDatabaseDumps.mockRejectedValue(new Error('gone'))
    for (let i = 0; i < 3; i += 1) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000)
      })
    }

    expect(
      await screen.findByText(/Stopped refreshing automatically/i),
    ).toBeInTheDocument()
    const calls = mockGetDatabaseDumps.mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000)
    })
    expect(mockGetDatabaseDumps.mock.calls.length).toBe(calls)
  })
})
