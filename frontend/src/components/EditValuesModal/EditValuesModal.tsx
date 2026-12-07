import { useState, useEffect } from 'react'
import {
  getCommonBsComponentVariables,
  getDatabaseVariables,
  updateComponentFile,
  rolloutComponentFileChange,
} from '../../services/api'
import YamlEditor from '../YamlEditor/YamlEditor'
import { getErrorMessage } from '@/utils/errors'
import type { ManagementType } from '@/types/domain'
import './EditValuesModal.css'

interface EditValuesSuccess {
  success: boolean
  rollout_started: boolean
  strategy: string
}

interface EditValuesModalProps {
  componentName: string
  onClose: () => void
  onSuccess?: (result: EditValuesSuccess) => void
  apiPrefix?: string
}

const EditValuesModal = ({
  componentName,
  onClose,
  onSuccess,
  apiPrefix = '/api/common-bs/components',
}: EditValuesModalProps) => {
  const [valuesYaml, setValuesYaml] = useState('')
  const [originalValuesYaml, setOriginalValuesYaml] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    loadValues()
  }, [componentName, apiPrefix])

  const loadValues = async () => {
    try {
      setLoading(true)
      setError(null)
      const getVariablesFunc =
        apiPrefix === '/api/databases'
          ? getDatabaseVariables
          : getCommonBsComponentVariables
      const data = await getVariablesFunc(componentName)
      const loadedValues = data.values_yaml || ''
      setValuesYaml(loadedValues)
      setOriginalValuesYaml(loadedValues)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load configuration'))
    } finally {
      setLoading(false)
    }
  }

  const hasChanges = valuesYaml !== originalValuesYaml

  const handleSave = async () => {
    if (!hasChanges) {
      setError('No changes to save')
      return
    }

    try {
      setSaving(true)
      setError(null)

      const componentType = (
        apiPrefix === '/api/databases' ? 'databases-catalog' : 'common-bs'
      ) as ManagementType

      await updateComponentFile(
        componentType,
        componentName,
        'values.yaml',
        valuesYaml,
      )

      const strategy = 'full_reinstall'
      const rolloutTarget = 'values.yaml'
      const confirmMessage =
        'Values saved. Apply full uninstall + reinstall now?'

      const shouldRollout = window.confirm(confirmMessage)
      if (shouldRollout) {
        await rolloutComponentFileChange(
          componentType,
          componentName,
          rolloutTarget,
          strategy,
        )
      }

      setOriginalValuesYaml(valuesYaml)
      if (onSuccess) {
        onSuccess({
          success: true,
          rollout_started: shouldRollout,
          strategy,
        })
      }
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to save configuration'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="modal-overlay edit-values-modal-overlay"
      style={{ backgroundColor: 'rgba(0, 0, 0, 0.75)', backdropFilter: 'none' }}
    >
      <div
        className="modal-content edit-values-modal"
        style={{ background: 'var(--bg-elevated)' }}
      >
        <div className="modal-header">
          <h2>Edit Configuration: {componentName}</h2>
          <button className="modal-close" onClick={onClose}>
            x
          </button>
        </div>
        <div className="modal-body">
          {loading ? (
            <div className="loading-message">Loading configuration...</div>
          ) : error && !valuesYaml ? (
            <div className="error-message">
              <strong>Error:</strong> {error}
              <button
                className="btn btn-secondary"
                onClick={loadValues}
                style={{ marginTop: '10px' }}
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {error && (
                <div className="error-message" style={{ marginBottom: '16px' }}>
                  <strong>Error:</strong> {error}
                </div>
              )}
              <div className="edit-values-content">
                {!valuesYaml ? (
                  <div>No `values.yaml` content found for this component.</div>
                ) : (
                  <div style={{ marginBottom: '16px' }}>
                    <div style={{ fontWeight: 600, marginBottom: '6px' }}>
                      values.yaml
                    </div>
                    <YamlEditor
                      value={valuesYaml}
                      onChange={setValuesYaml}
                      originalValue={originalValuesYaml}
                      filename="values.yaml"
                      rows={25}
                    />
                  </div>
                )}
              </div>
            </>
          )}
        </div>
        <div className="modal-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onClose}
            disabled={saving}
          >
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleSave}
            disabled={saving || loading || !hasChanges}
          >
            {saving ? 'Saving...' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default EditValuesModal
