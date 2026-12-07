import { useCallback, useEffect, useState } from 'react'
import { getAppVolumes, type AppVolumes } from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { Skeleton } from './Skeleton'
import VolumeTable from './VolumeTable'
import { useVolumeActions } from './useVolumeActions'

/** Data volumes of an app (admin-only). They outlive an uninstall, so they are listed here too. */
export default function AppStorage({
  name,
  refreshKey = 0,
}: {
  name: string
  refreshKey?: number
}) {
  const [data, setData] = useState<AppVolumes | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await getAppVolumes(name))
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load volumes.'))
    }
  }, [name])

  useEffect(() => {
    void load()
  }, [load, refreshKey])

  const actions = useVolumeActions(load)

  return (
    <section className="v2-pods v2-hist" aria-label="Storage">
      <div className="v2-pods-head">
        <h2>Storage</h2>
      </div>
      {data === null && !error ? (
        <div role="status" aria-busy="true" aria-label="Loading storage">
          <Skeleton w="100%" h={44} radius={6} />
        </div>
      ) : data === null ? (
        <p className="v2-res-note">{error}</p>
      ) : data.volumes.length === 0 ? (
        <p className="v2-res-note">
          No data volumes found for this app in {data.namespace}.
        </p>
      ) : (
        <>
          <p className="v2-res-note">
            Data volumes stay after an uninstall, so a reinstall can reuse them.
            Delete one only when you no longer need the data.
          </p>
          <VolumeTable
            volumes={data.volumes}
            busyKey={actions.busyKey}
            onDelete={actions.remove}
          />
        </>
      )}
      {actions.error && <div className="error-message">{actions.error}</div>}
    </section>
  )
}
