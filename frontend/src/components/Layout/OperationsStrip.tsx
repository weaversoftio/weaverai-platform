import { Trans, useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link } from 'react-router-dom'
import { useServingOps } from '@/contexts/ServingOpsContext'
import './OperationsStrip.css'

function phaseLabel(phase: string, t: TFunction) {
  if (phase === 'uploading') return t('shell.operations.uploading')
  if (phase === 'extracting') return t('shell.operations.extracting')
  if (phase === 'verifying') return t('shell.operations.verifying')
  if (phase === 'finalizing') return t('shell.operations.finalizing')
  return phase
}

const OperationsStrip = () => {
  const { t } = useTranslation()
  const ops = useServingOps()
  if (!ops) return null
  const { visible, hide } = ops
  if (!visible.length) return null

  const failure = visible.find((op) => op.status === 'failed')
  const current =
    failure ||
    visible.find((op) => op.status === 'running' || op.status === 'queued') ||
    visible[0]
  const more = visible.length - 1

  return (
    <div
      className={`serving-ops-strip${current.status === 'failed' ? ' is-failed' : ''}`}
      role="status"
    >
      <div className="serving-ops-strip-main">
        {current.status === 'failed' ? (
          <span>
            {current.error ? (
              // Backend text goes in as elements, never through the
              // translation string, so it cannot be parsed as markup.
              <Trans
                i18nKey="shell.operations.failedImportWithError"
                components={{
                  model: <bdi>{current.gallery_model_name}</bdi>,
                  error: <bdi>{current.error}</bdi>,
                }}
              />
            ) : (
              t('shell.operations.failedImport', {
                model: current.gallery_model_name,
              })
            )}
          </span>
        ) : (
          <span>
            {current.size_bytes
              ? t('shell.operations.progressWithSize', {
                  phase: phaseLabel(current.phase, t),
                  model: current.gallery_model_name,
                  size: Math.round(current.size_bytes / 1024 ** 2),
                })
              : t('shell.operations.progress', {
                  phase: phaseLabel(current.phase, t),
                  model: current.gallery_model_name,
                })}
          </span>
        )}
        {more > 0 && (
          <Link
            to="/inference/models#gallery-imports"
            className="serving-ops-strip-more"
          >
            {t('shell.operations.more', { count: more })}
          </Link>
        )}
      </div>
      <button
        type="button"
        className="serving-ops-strip-hide"
        aria-label={t('shell.operations.hide')}
        onClick={() => hide(current.id)}
      >
        ×
      </button>
    </div>
  )
}

export default OperationsStrip
