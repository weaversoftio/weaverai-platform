import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import ModelImportsPanel from './ModelImportsPanel'

const mockOps = vi.fn()
const mockHist = vi.fn()
let mockIsAdmin = true

vi.mock('@/services/api', () => ({
  getModelUploadOperations: () => mockOps(),
  getModelUploadOperationHistory: () => mockHist(),
  cancelModelUploadOperation: vi.fn(),
  retryModelUploadOperation: vi.fn(),
  dismissModelUploadOperation: vi.fn(),
  clearModelUploadOperationHistory: vi.fn(),
}))

vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => async () => true,
}))

describe('ModelImportsPanel', () => {
  beforeEach(() => {
    mockIsAdmin = true
    mockOps.mockResolvedValue({ operations: [] })
    mockHist.mockResolvedValue({ operations: [] })
  })

  it('hides when empty', async () => {
    const { container } = render(
      <MemoryRouter>
        <ModelImportsPanel />
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(mockOps).toHaveBeenCalled()
      expect(mockHist).toHaveBeenCalled()
    })
    expect(screen.queryByRole('heading', { name: 'Gallery imports' })).not.toBeInTheDocument()
    expect(container.querySelector('#gallery-imports')).toBeNull()
  })

  it('hides mutation buttons for viewers', async () => {
    mockIsAdmin = false
    mockOps.mockResolvedValue({
      operations: [
        {
          id: 1,
          gallery_model_name: 'qwen',
          target_node: 'gpu-1',
          namespace: 'inference',
          phase: 'extracting',
          status: 'running',
          started_at: new Date().toISOString(),
        },
      ],
    })
    render(
      <MemoryRouter>
        <ModelImportsPanel />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/Extracting qwen/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear history' })).not.toBeInTheDocument()
  })

  it('shows extract percent remaining', async () => {
    mockOps.mockResolvedValue({
      operations: [
        {
          id: 2,
          gallery_model_name: 'qwen',
          target_node: 'gpu-1',
          namespace: 'inference',
          phase: 'extracting',
          progress_percent: 40,
          status: 'running',
          started_at: new Date().toISOString(),
        },
      ],
    })
    render(
      <MemoryRouter>
        <ModelImportsPanel />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/40% done · 60% left/)).toBeInTheDocument()
  })

  it('shows upload percent while phase is uploading', async () => {
    mockOps.mockResolvedValue({
      operations: [
        {
          id: 3,
          gallery_model_name: 'qwen',
          target_node: 'gpu-1',
          namespace: 'inference',
          phase: 'uploading',
          progress_percent: 17,
          size_bytes: 41 * 1024 ** 3,
          status: 'running',
          started_at: new Date().toISOString(),
        },
      ],
    })
    render(
      <MemoryRouter>
        <ModelImportsPanel />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/Uploading qwen/)).toBeInTheDocument()
    expect(
      await screen.findByText(/17% uploaded · 83% left/),
    ).toBeInTheDocument()
  })

  it('shows verifying percent remaining', async () => {
    mockOps.mockResolvedValue({
      operations: [
        {
          id: 4,
          gallery_model_name: 'qwen',
          target_node: 'gpu-1',
          namespace: 'inference',
          phase: 'verifying',
          progress_percent: 88,
          status: 'running',
          started_at: new Date().toISOString(),
        },
      ],
    })
    render(
      <MemoryRouter>
        <ModelImportsPanel />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/Verifying qwen/)).toBeInTheDocument()
    expect(await screen.findByText(/88% done · 12% left/)).toBeInTheDocument()
  })
})
