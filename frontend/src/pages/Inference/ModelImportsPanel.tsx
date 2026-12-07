import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '@/auth/AuthContext'
import CopyButton from '@/components/CopyButton/CopyButton'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import { startAdaptivePoll } from '@/utils/adaptivePoll'
import {
  cancelModelUploadOperation,
  clearModelUploadOperationHistory,
  dismissModelUploadOperation,
  getModelUploadOperationHistory,
  getModelUploadOperations,
  retryModelUploadOperation,
} from '@/services/api'
import { getErrorMessage } from '@/utils/errors'
import { formatBytes } from '@/utils/formatBytes'
import type { ModelImportOperation } from '@/types/domain'

function phaseLabel(phase: string) {
  const map: Record<string, string> = {
    queued: 'Queued',
    uploading: 'Uploading',
    extracting: 'Extracting',
    verifying: 'Verifying',
    finalizing: 'Finalizing',
  }
  return map[phase] || phase
}

const ModelImportsPanel = () => {
  const { isAdmin } = useAuth()
  const navigate = useNavigate()
  const confirm = useConfirm()
  const [live, setLive] = useState<ModelImportOperation[]>([])
  const [history, setHistory] = useState<ModelImportOperation[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)

  // Resolves true while an import is running/queued; rethrows so the poller
  // backs off. Also used directly after cancel/retry/dismiss actions.
  const fetchOps = useCallback(async () => {
    try {
      const [liveData, histData] = await Promise.all([
        getModelUploadOperations(),
        getModelUploadOperationHistory(),
      ])
      const ops = liveData.operations || []
      setLive(ops)
      setHistory(histData.operations || [])
      setError(null)
      return ops.some((op) => op.status === 'running' || op.status === 'queued')
    } catch (err) {
      setError(getErrorMessage(err, 'Could not load imports'))
      throw err
    }
  }, [])

  const load = useCallback(async () => {
    try {
      await fetchOps()
    } catch {
      /* error state already set */
    }
  }, [fetchOps])

  useEffect(
    // Faster (3 s) while imports are live so upload % updates after leaving the
    // upload page (the browser reports every ~2 s); slow when idle.
    () => startAdaptivePoll(fetchOps, { activeMs: 3000, idleMs: 30000 }),
    [fetchOps],
  )

  const inProgress = live.filter(
    (op) => op.status === 'running' || op.status === 'queued',
  )
  const needsAttention = live.filter((op) => op.status === 'failed')
  const record = history

  if (!error && inProgress.length === 0 && needsAttention.length === 0 && record.length === 0) {
    return null
  }

  return (
    <section id="gallery-imports" className="inference-downloaded-section">
      <div className="inference-imports-heading">
        <h2 className="inference-section-title">Gallery imports</h2>
        {isAdmin && record.length > 0 && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={async () => {
              const ok = await confirm({
                title: 'Clear history',
                message: 'Remove finished import records? Live work is untouched.',
                confirmLabel: 'Clear history',
                cancelLabel: 'Cancel',
              })
              if (!ok) return
              await clearModelUploadOperationHistory()
              await load()
            }}
          >
            Clear history
          </button>
        )}
      </div>
      <p className="inference-section-lead">
        Archive uploads continue on the node after the browser transfer.
        Extract, verify, and finalize stay here.
      </p>
      {error && (
        <div className="inference-error-block" role="alert">
          {error}
        </div>
      )}

      {inProgress.length > 0 && (
        <ul className="inference-activity-list">
          {inProgress.map((op) => (
            <li key={op.id}>
              <div>
                <strong>
                  {phaseLabel(op.phase)} {op.gallery_model_name}
                </strong>
                <div className="inference-section-meta">
                  {op.target_node}
                  {op.size_bytes != null ? ` · ${formatBytes(op.size_bytes)}` : ''}
                  {(op.phase === 'extracting' ||
                    op.phase === 'uploading' ||
                    op.phase === 'verifying' ||
                    op.phase === 'finalizing') &&
                  typeof op.progress_percent === 'number'
                    ? op.phase === 'uploading'
                      ? ` · ${op.progress_percent}% uploaded · ${Math.max(0, 100 - op.progress_percent)}% left`
                      : ` · ${op.progress_percent}% done · ${Math.max(0, 100 - op.progress_percent)}% left`
                    : ''}
                </div>
              </div>
              {isAdmin && op.phase !== 'finalizing' && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={busyId === op.id}
                  onClick={async () => {
                    setBusyId(op.id)
                    try {
                      await cancelModelUploadOperation(op.id)
                      await load()
                    } catch (err) {
                      setError(getErrorMessage(err, 'Could not cancel'))
                    } finally {
                      setBusyId(null)
                    }
                  }}
                >
                  Cancel
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {needsAttention.length > 0 && (
        <>
          <h3 className="inference-section-title">Needs attention</h3>
          <ul className="inference-activity-list">
            {needsAttention.map((op) => (
              <li key={op.id}>
                <div>
                  <strong>{op.gallery_model_name}</strong>
                  <div className="inference-section-meta">{op.error}</div>
                  {op.error && <CopyButton text={op.error} label="Copy error" />}
                </div>
                {isAdmin && (
                  <div className="inference-activity-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={async () => {
                        const result = await retryModelUploadOperation(op.id)
                        navigate('/inference/model-gallery/upload', {
                          state: {
                            node: result.target_node,
                            name: result.gallery_model_name,
                          },
                        })
                      }}
                    >
                      Retry
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={async () => {
                        await dismissModelUploadOperation(op.id)
                        await load()
                      }}
                    >
                      Dismiss
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {record.length > 0 && (
        <>
          <h3 className="inference-section-title">Recent imports</h3>
          <ul className="inference-activity-list">
            {record.map((op) => (
              <li key={`hist-${op.id}`}>
                <div>
                  <strong>{op.gallery_model_name}</strong>
                  <div className="inference-section-meta">
                    {op.status}
                    {op.finished_at ? ` · ${op.finished_at}` : ''}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

export default ModelImportsPanel
