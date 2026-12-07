// frontend/src/pages/Inference/GatewayModelsPanel.tsx
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  deleteGatewayModel,
  getGatewayModels,
  listGatewayModelEntries,
} from '@/services/api'
import { useAuth } from '@/auth/AuthContext'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'
import type { GatewayModelEntry } from '@/types/domain'
import { IconPencil, IconTrash } from '@/v2/icons'
import GatewayModelModal from './GatewayModelModal'
import './Inference.css'

function limitsText(m: GatewayModelEntry): string {
  const parts: string[] = []
  if (m.max_budget != null) {
    parts.push(
      `$${m.max_budget}${m.budget_duration ? ` / ${m.budget_duration}` : ''}`,
    )
  }
  if (m.rpm != null) parts.push(`${m.rpm} rpm`)
  if (m.tpm != null) parts.push(`${m.tpm} tpm`)
  return parts.length ? parts.join(' · ') : '—'
}

// LiteLLM can take a few seconds to list a model it just created (or stop
// listing one it just deleted), so after a change we re-read a few times and
// show the change optimistically in the meantime.
const SETTLE_DELAYS_MS = [2000, 5000, 10000, 20000]

export default function GatewayModelsPanel() {
  const { isAdmin } = useAuth()
  const confirm = useConfirm()
  const [models, setModels] = useState<GatewayModelEntry[] | null>(null)
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<GatewayModelEntry | null>(null)
  const [pendingAdds, setPendingAdds] = useState<GatewayModelEntry[]>([])
  const [removedIds, setRemovedIds] = useState<string[]>([])
  const timers = useRef<number[]>([])

  const load = useCallback(
    async (quiet = false) => {
      try {
        if (isAdmin) {
          const res = await listGatewayModelEntries()
          setModels(res.models)
          // Drop optimistic changes the gateway now reflects.
          setPendingAdds((p) =>
            p.filter(
              (a) => !res.models.some((m) => m.model_name === a.model_name),
            ),
          )
          setRemovedIds((r) =>
            r.filter((id) => res.models.some((m) => m.model_id === id)),
          )
        } else {
          const res = await getGatewayModels()
          setModels(
            res.models.map((m) => ({
              ...m,
              model_id: null,
              has_api_key: false,
            })),
          )
        }
        setUnavailable(false)
      } catch {
        // Gateway not installed/reachable: nothing to show. A failed re-read
        // while settling a change keeps what is already on screen.
        if (quiet) return
        setModels([])
        setUnavailable(true)
      }
    },
    [isAdmin],
  )

  useEffect(() => {
    void load()
  }, [load])

  useEffect(
    () => () => {
      timers.current.forEach((t) => window.clearTimeout(t))
    },
    [],
  )

  const settle = () => {
    timers.current.forEach((t) => window.clearTimeout(t))
    timers.current = []
    void load(true)
    SETTLE_DELAYS_MS.forEach((ms, i) => {
      timers.current.push(
        window.setTimeout(async () => {
          await load(true)
          if (i === SETTLE_DELAYS_MS.length - 1) {
            setPendingAdds([])
            setRemovedIds([])
          }
        }, ms),
      )
    })
  }

  const remove = async (m: GatewayModelEntry) => {
    if (!m.model_id) return
    const ok = await confirm({
      title: 'Are you sure?',
      message:
        `Delete "${m.model_name}" from the gateway? Apps using this model name will stop working.` +
        (m.api_base?.includes('.svc.cluster.local')
          ? ' This looks like a model deployed on this cluster; deleting it only removes the gateway entry, not the deployment.'
          : ''),
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    try {
      await deleteGatewayModel(m.model_id)
      setError(null)
      setRemovedIds((r) => [...r, m.model_id as string])
      settle()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to delete the model'))
    }
  }

  if (!models || unavailable) return null
  if (!isAdmin && models.length === 0) return null
  const shown = [
    ...models.filter((m) => !m.model_id || !removedIds.includes(m.model_id)),
    ...pendingAdds.filter(
      (a) => !models.some((m) => m.model_name === a.model_name),
    ),
  ]

  return (
    <section id="gateway-models" className="inference-serving-section">
      <div className="gw-head">
        <div>
          <h2 className="inference-section-title">Gateway models</h2>
          <p className="inference-section-lead">
            Models registered on the LiteLLM gateway.
          </p>
        </div>
        {isAdmin && (
          <button
            type="button"
            className="gw-add-btn"
            aria-label="Add model"
            title="Add model"
            onClick={() => setAdding(true)}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
        )}
      </div>
      {error && <div className="gw-error">{error}</div>}
      {shown.length > 0 && (
        <table className="inference-models-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Provider</th>
              <th>Backing model</th>
              <th>Endpoint</th>
              <th>Mode</th>
              <th>Limits</th>
              {isAdmin && <th />}
            </tr>
          </thead>
          <tbody>
            {shown.map((m) => (
              <tr key={m.model_id ?? m.model_name}>
                <td>{m.model_name}</td>
                <td>{m.provider || '—'}</td>
                <td>{m.backing_model || '—'}</td>
                <td>{m.api_base || '—'}</td>
                <td>{m.mode || '—'}</td>
                <td>{limitsText(m)}</td>
                {isAdmin && (
                  <td className="gw-row-actions">
                    {m.model_id && m.db_model === false && (
                      <span className="gw-hint">Managed in config</span>
                    )}
                    {m.model_id && m.db_model !== false && (
                      <>
                        <button
                          type="button"
                          className="gw-icon-btn"
                          aria-label={`Edit ${m.model_name}`}
                          title="Edit"
                          onClick={() => setEditing(m)}
                        >
                          <IconPencil size={15} />
                        </button>
                        <button
                          type="button"
                          className="gw-icon-btn gw-icon-btn-danger"
                          aria-label={`Delete ${m.model_name}`}
                          title="Delete"
                          onClick={() => void remove(m)}
                        >
                          <IconTrash size={15} />
                        </button>
                      </>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {(adding || editing) && (
        <GatewayModelModal
          editing={editing ?? undefined}
          onClose={() => {
            setAdding(false)
            setEditing(null)
          }}
          onSaved={(saved) => {
            setAdding(false)
            setEditing(null)
            if (saved) setPendingAdds((p) => [...p, saved])
            setError(null)
            settle()
          }}
        />
      )}
    </section>
  )
}
