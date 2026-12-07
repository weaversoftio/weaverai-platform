import type { VolumeInfo } from '@/services/api'

/** Volumes with a Delete button; a volume a running pod mounts cannot be deleted. */
export default function VolumeTable({
  volumes,
  showNamespace = false,
  busyKey,
  onDelete,
}: {
  volumes: VolumeInfo[]
  showNamespace?: boolean
  busyKey: string | null
  onDelete: (volume: VolumeInfo) => void
}) {
  return (
    <table className="v2-hist-table">
      <thead>
        <tr>
          <th>Volume</th>
          {showNamespace && <th>Namespace</th>}
          <th>Size</th>
          <th>Status</th>
          <th>Used by</th>
          <th aria-label="Actions" />
        </tr>
      </thead>
      <tbody>
        {volumes.map((v) => {
          const key = `${v.namespace}/${v.name}`
          const inUse = v.in_use_by.length > 0
          return (
            <tr key={key}>
              <td>{v.name}</td>
              {showNamespace && <td>{v.namespace}</td>}
              <td>{v.size ?? '—'}</td>
              <td>{v.status ?? '—'}</td>
              <td>{inUse ? v.in_use_by.join(', ') : 'nothing'}</td>
              <td>
                <button
                  type="button"
                  className="v2-btn v2-btn-sm"
                  disabled={inUse || busyKey === key}
                  title={
                    inUse
                      ? 'A running pod mounts this volume'
                      : 'Delete this volume and its data'
                  }
                  onClick={() => onDelete(v)}
                >
                  {busyKey === key ? 'Deleting...' : 'Delete'}
                </button>
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
