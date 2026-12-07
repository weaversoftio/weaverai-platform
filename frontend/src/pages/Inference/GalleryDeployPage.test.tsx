import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ConfirmProvider } from '@/components/ConfirmDialog/ConfirmDialog'
import type { DeploymentProfileItem, GpuDevice } from '@/types/domain'
import GalleryDeployPage, {
  GPU_UTIL_SOFT_CAP,
  profileCardDisabled,
  projectedGpuUtilization,
} from './GalleryDeployPage'

const mockGetDeploymentProfiles = vi.fn()
const mockGetGpuDevices = vi.fn()
const mockGetModelGalleryVllmImage = vi.fn()
const mockGetSuggestedExternalHostname = vi.fn()
const mockDeployInferenceModel = vi.fn()

vi.mock('../../services/api', () => ({
  getDeploymentProfiles: (...a: unknown[]) => mockGetDeploymentProfiles(...a),
  getGpuDevices: (...a: unknown[]) => mockGetGpuDevices(...a),
  getModelGalleryVllmImage: (...a: unknown[]) =>
    mockGetModelGalleryVllmImage(...a),
  getSuggestedExternalHostname: (...a: unknown[]) =>
    mockGetSuggestedExternalHostname(...a),
  deployInferenceModel: (...a: unknown[]) => mockDeployInferenceModel(...a),
}))

function profile(
  partial: Partial<DeploymentProfileItem> &
    Pick<DeploymentProfileItem, 'key' | 'label'>,
): DeploymentProfileItem {
  return {
    description: '',
    good_for: 'test models',
    cpu_request: '2',
    cpu_limit: '8',
    memory_request: '8Gi',
    memory_limit: '16Gi',
    gpu_count: 1,
    gpu_memory_utilization: 0.15,
    max_model_len: 8192,
    effective_max_model_len: 8192,
    context_capped: false,
    tensor_parallel_size: 1,
    extra_args: '--max-model-len 8192 --gpu-memory-utilization 0.15',
    available: true,
    recommended: false,
    ...partial,
  }
}

function device(partial: Partial<GpuDevice> = {}): GpuDevice {
  return {
    index: 0,
    uuid: 'GPU-a',
    name: 'NVIDIA H100',
    memory_used_mib: 1024,
    memory_total_mib: 81559,
    memory_free_mib: 80535,
    cdi_device: 'k8s.device-plugin.nvidia.com/gpu=GPU-a',
    processes: [],
    committed_utilization: 0.15,
    ...partial,
  }
}

function renderDeploy(extraPrefill: Record<string, unknown> = {}) {
  return render(
    <ConfirmProvider>
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/inference/model-gallery/deploy',
            state: {
              prefill: {
                gallery_model_name: 'bge-m3',
                target_node: 'gpu-1',
                name: 'bge-m3',
                host_path: '/srv/weaver/models/bge-m3',
                ...extraPrefill,
              },
            },
          },
        ]}
      >
        <Routes>
          <Route
            path="/inference/model-gallery/deploy"
            element={<GalleryDeployPage />}
          />
        </Routes>
      </MemoryRouter>
    </ConfirmProvider>,
  )
}

describe('gallery deploy helpers', () => {
  it('disables GPU profiles that do not fit', () => {
    expect(profileCardDisabled({ available: false, gpu_count: 1 })).toBe(true)
    expect(profileCardDisabled({ available: true, gpu_count: 1 })).toBe(false)
    expect(profileCardDisabled({ available: false, gpu_count: 0 })).toBe(false)
  })

  it('projects utilization against the 0.9 soft cap', () => {
    expect(projectedGpuUtilization(0.15, 0.55)).toBeCloseTo(0.7)
    expect(projectedGpuUtilization(0.3, 0.65)).toBeGreaterThan(
      GPU_UTIL_SOFT_CAP,
    )
  })
})

describe('GalleryDeployPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGetSuggestedExternalHostname.mockResolvedValue({
      hostname: 'bge-m3.example',
    })
    mockGetModelGalleryVllmImage.mockResolvedValue({
      node: 'gpu-1',
      image: 'vllm/vllm-openai:latest',
      present: true,
    })
    mockGetGpuDevices.mockResolvedValue({
      node: 'gpu-1',
      time_slicing_enabled: true,
      devices: [device()],
    })
    mockGetDeploymentProfiles.mockResolvedValue({
      recommended: 'chat-small',
      profiles: [
        profile({
          key: 'chat-small',
          label: 'Size · Small (<8 GiB)',
          group: 'by-size',
          band: '<8 GiB',
          recommended: true,
        }),
        profile({
          key: 'chat-large',
          label: 'Size · Large (20 GiB+)',
          group: 'by-size',
          band: '20 GiB+',
          gpu_memory_utilization: 0.85,
          extra_args: '--max-model-len 16384 --gpu-memory-utilization 0.85',
          available: false,
          unavailable_reason:
            'Committed GPU utilization would be 1.00 (soft cap 0.90)',
        }),
      ],
    })
  })

  it('preselects the recommended profile and disables ones that do not fit', async () => {
    renderDeploy()
    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Size · Small/ }),
      ).toBeInTheDocument()
    })
    expect(screen.getByText('Recommended')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /Size · Large/ }),
    ).toBeDisabled()
    expect(
      screen.getByRole('button', { name: /Let Kubernetes choose/ }),
    ).toHaveClass('is-selected')
  })

  it('forwards gallery metadata and renders context tiers with clamping', async () => {
    mockGetDeploymentProfiles.mockResolvedValue({
      recommended: 'chat-small',
      model_context: 32768,
      profiles: [
        profile({
          key: 'chat-small',
          label: 'Size · Small (<8 GiB)',
          group: 'by-size',
          recommended: true,
        }),
        profile({
          key: 'context-small',
          label: 'Context · Small (32K)',
          group: 'by-context',
          band: '32K',
          max_model_len: 32768,
          effective_max_model_len: 32768,
        }),
        profile({
          key: 'context-medium',
          label: 'Context · Medium (128K)',
          group: 'by-context',
          band: '128K',
          max_model_len: 131072,
          effective_max_model_len: 32768,
          context_capped: true,
          available: false,
          unavailable_reason:
            "Model's native context is 32,768 tokens; this profile needs at least 131,072",
        }),
      ],
    })
    renderDeploy({
      model_context: 32768,
      weight_bytes: 4_000_000_000,
      model_type: 'qwen2',
    })
    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Context · Small/ }),
      ).toBeInTheDocument()
    })
    expect(mockGetDeploymentProfiles).toHaveBeenCalledWith(
      expect.objectContaining({
        model_context: 32768,
        weight_bytes: 4_000_000_000,
        model_type: 'qwen2',
      }),
    )
    expect(
      screen.getByRole('group', { name: 'By model size' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('group', { name: 'By context length' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Model native context: 32,768 tokens/),
    ).toBeInTheDocument()
    const capped = screen.getByRole('button', {
      name: /Context · Medium/,
    })
    expect(capped).toBeDisabled()
    expect(capped).toHaveTextContent('(model max)')
    expect(capped).toHaveTextContent('needs at least 131,072')
  })

  it('shows physical GPU cards with committed VRAM and Kubernetes choose selected', async () => {
    renderDeploy()
    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /NVIDIA H100/ }),
      ).toBeInTheDocument()
    })
    expect(screen.getByText(/Committed VRAM 15%/)).toBeInTheDocument()
    const scheduler = screen.getByRole('button', {
      name: /Let Kubernetes choose/,
    })
    expect(scheduler).toHaveClass('is-selected')
    expect(
      screen.getByRole('button', { name: /NVIDIA H100/ }),
    ).not.toHaveClass('is-selected')
    fireEvent.click(screen.getByRole('button', { name: /NVIDIA H100/ }))
    expect(
      screen.getByRole('button', { name: /NVIDIA H100/ }),
    ).toHaveClass('is-selected')
    expect(
      screen.getAllByText(/Projected VRAM reservation/).length,
    ).toBeGreaterThan(0)
    expect(screen.getByText(/Recommended maximum: 90%/)).toBeInTheDocument()
  })
})
