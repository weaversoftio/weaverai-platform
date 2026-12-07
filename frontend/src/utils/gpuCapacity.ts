import type { NodeGpuCapacity, NodeGpuResourceCapacity } from '@/types/domain'

export function formatGpuResourceLabel(resource: string): string {
  if (resource === 'nvidia.com/gpu') return 'NVIDIA GPU'
  if (resource === 'amd.com/gpu') return 'AMD GPU'
  if (resource.startsWith('nvidia.com/mig-')) return `MIG ${resource.replace('nvidia.com/mig-', '')}`
  return resource
}

export function formatNodeGpuCapacitySummary(
  capacity: NodeGpuCapacity | null | undefined,
): string {
  if (!capacity) return ''
  if (!capacity.has_gpu || capacity.resources.length === 0) {
    return 'No GPUs on this node — deploy with GPU count 0 (CPU-only).'
  }
  return capacity.resources
    .map(
      (r) =>
        `${r.free} of ${r.allocatable} ${formatGpuResourceLabel(r.resource)} free (${r.allocated} in use)`,
    )
    .join(' · ')
}

export function findNodeGpuResource(
  capacity: NodeGpuCapacity | null | undefined,
  resource: string,
): NodeGpuResourceCapacity | undefined {
  return capacity?.resources.find((r) => r.resource === resource)
}
