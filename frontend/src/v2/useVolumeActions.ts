import { useState } from 'react'
import { deleteVolume, type VolumeInfo } from '@/services/api'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'

/** Confirm, delete and report a volume deletion; calls `reload` afterwards. */
export function useVolumeActions(reload: () => Promise<void> | void) {
  const confirm = useConfirm()
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const remove = async (v: VolumeInfo) => {
    const ok = await confirm({
      title: 'Delete this volume?',
      message: `Delete ${v.name}${v.size ? ` (${v.size})` : ''} in ${v.namespace}? The data on it is erased and cannot be recovered.`,
      confirmLabel: 'Delete volume',
      danger: true,
    })
    if (!ok) return
    setBusyKey(`${v.namespace}/${v.name}`)
    setError(null)
    try {
      await deleteVolume(v.namespace, v.name)
      await reload()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to delete the volume.'))
    } finally {
      setBusyKey(null)
    }
  }

  return { busyKey, error, remove }
}
