/** One-line, plain-language hints for the pod reasons users run into most. */
const HINTS: Record<string, string> = {
  ImagePullBackOff:
    "Can't pull the image: check the tag and the registry credentials.",
  ErrImagePull:
    "Can't pull the image: check the tag and the registry credentials.",
  InvalidImageName: 'The image name is not valid.',
  CrashLoopBackOff: 'The container keeps crashing: open Logs.',
  CreateContainerConfigError:
    'A Secret or ConfigMap it needs is missing or invalid.',
  CreateContainerError:
    'The container could not be created: check its configuration.',
  OOMKilled: 'Ran out of memory: raise the memory limit.',
  Unschedulable:
    'No node can run it: not enough CPU or memory, or no matching node.',
  ContainerCreating: 'Still starting.',
  PodInitializing: 'Init containers are still running.',
  Evicted:
    'Evicted from its node, usually because the node ran low on resources.',
}

export const podReasonHint = (reason?: string | null): string | null =>
  (reason && HINTS[reason]) || null
