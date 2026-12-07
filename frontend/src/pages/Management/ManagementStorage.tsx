import { useCallback, useEffect, useState } from 'react'
import { getUnusedVolumes, type VolumeInfo } from '../../services/api'
import { getErrorMessage } from '../../utils/errors'
import VolumeTable from '../../v2/VolumeTable'
import { useVolumeActions } from '../../v2/useVolumeActions'

/** Data volumes left behind by uninstalled apps: no installed release and no running pod uses them. */
const ManagementStorage = () => {
  const [volumes, setVolumes] = useState<VolumeInfo[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setVolumes(await getUnusedVolumes())
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load volumes.'))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const actions = useVolumeActions(load)

  return (
    <div className="mgmt-section">
      <p className="page-description" style={{ marginBottom: 16 }}>
        Uninstalling an app keeps its data volumes. These volumes belong to a
        Helm release that is no longer installed and no running pod uses them.
        Deleting a volume erases its data permanently.
      </p>
      {(error || actions.error) && (
        <div
          className="apps-bundle-form__error"
          role="alert"
          style={{ marginBottom: 12 }}
        >
          {error || actions.error}
        </div>
      )}
      {volumes === null ? (
        error ? null : (
          <p>Loading…</p>
        )
      ) : volumes.length === 0 ? (
        <p className="apps-bundle-form__hint">No unused volumes found.</p>
      ) : (
        <VolumeTable
          volumes={volumes}
          showNamespace
          busyKey={actions.busyKey}
          onDelete={actions.remove}
        />
      )}
    </div>
  )
}

export default ManagementStorage
