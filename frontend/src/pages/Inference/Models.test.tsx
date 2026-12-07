import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { ConfirmProvider } from '@/components/ConfirmDialog/ConfirmDialog'
import Models from './Models'

const mockGetInferenceDeployments = vi.fn()
const mockGetInferenceDeploymentStatus = vi.fn()
const mockGetGpuOperatorStatus = vi.fn()

vi.mock('@/services/api', () => ({
  getInferenceDeployments: (...a: unknown[]) =>
    mockGetInferenceDeployments(...a),
  getInferenceDeploymentStatus: (...a: unknown[]) =>
    mockGetInferenceDeploymentStatus(...a),
  getGpuOperatorStatus: (...a: unknown[]) => mockGetGpuOperatorStatus(...a),
  getModelUploadOperations: () => Promise.resolve({ operations: [] }),
  getModelUploadOperationHistory: () => Promise.resolve({ operations: [] }),
  restartInferenceDeployment: vi.fn(),
  stopInferenceDeployment: vi.fn(),
  deleteInferenceDeployment: vi.fn(),
  updateInferenceDeployment: vi.fn(),
  createInferenceHttpRoute: vi.fn(),
  addInferenceModelToGateway: vi.fn(),
  getSuggestedExternalHostname: vi.fn(),
}))

vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: true, isViewer: false }),
}))

function renderModels(highlight?: string) {
  return render(
    <ConfirmProvider>
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/inference/models',
            state: highlight ? { highlight } : {},
          },
        ]}
      >
        <Models />
      </MemoryRouter>
    </ConfirmProvider>,
  )
}

describe('Models', () => {
  beforeEach(() => {
    mockGetInferenceDeployments.mockReset()
    mockGetInferenceDeploymentStatus.mockReset()
    mockGetGpuOperatorStatus.mockReset()
    mockGetGpuOperatorStatus.mockResolvedValue({ installed: true })
    vi.spyOn(window, 'alert').mockImplementation(() => undefined)
  })

  it('highlights a deployment from gallery navigation and labels pods', async () => {
    mockGetInferenceDeployments.mockResolvedValue([
      {
        name: 'qwen-32b',
        model_name: 'qwen-32b',
        namespace: 'inference',
        replicas: 1,
        status: 'running',
        platform_managed: true,
      },
    ])
    mockGetInferenceDeploymentStatus.mockResolvedValue({
      display_status: 'running',
      ready_replicas: 1,
      desired_replicas: 2,
      current_replicas: 1,
      pod_ready_containers: 1,
      pod_total_containers: 1,
      gpu_pinning_enabled: true,
      gpu_device_index: 0,
      gpu_device_uuid: 'GPU-AAAA',
      gpu_memory_used_mib: 1024,
      gpu_memory_total_mib: 8192,
      gpu_reserved_util: 0.85,
      gpu_count: 1,
      gpu_resource: 'nvidia.com/gpu',
      pods: [{ name: 'qwen-32b-a', status: 'Running', ready: '1/1' }],
    })
    renderModels('qwen-32b')
    await waitFor(() => {
      expect(screen.getAllByText('qwen-32b').length).toBeGreaterThan(0)
    })
    await waitFor(() => {
      expect(screen.getByText('1 / 2 pods ready')).toBeInTheDocument()
    })
    expect(screen.getByText(/Containers: 1 \/ 1/)).toBeInTheDocument()
    expect(screen.getByText(/vLLM reservation 85%/)).toBeInTheDocument()
    const row = document.querySelector('[data-deployment-name="qwen-32b"]')
    expect(row).toHaveClass('inference-row-highlight')
    expect(window.alert).not.toHaveBeenCalled()
    await act(async () => {
      await Promise.resolve()
    })
  })
})
