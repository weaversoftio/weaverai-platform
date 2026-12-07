import { useState, useEffect } from 'react'
import { getCommonBsComponentVariables } from '../../services/api'
import YamlEditor from '../YamlEditor/YamlEditor'
import { getErrorMessage } from '@/utils/errors'
import type { ComponentVariable } from '@/types/domain'
import './InstallModal.css'

type PipelineVarDef = ComponentVariable | string

interface InstallModalProps {
  componentName: string
  onClose: () => void
  onInstall: (variables: Record<string, unknown>) => void
  apiPrefix?: string
}

const InstallModal = ({
  componentName,
  onClose,
  onInstall,
  apiPrefix = '/api/common-bs/components',
}: InstallModalProps) => {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [pipelineVars, setPipelineVars] = useState<
    Record<string, PipelineVarDef>
  >({})
  const [valuesYaml, setValuesYaml] = useState('')
  const [originalValuesYaml, setOriginalValuesYaml] = useState('')
  const [formData, setFormData] = useState<Record<string, unknown>>({})

  useEffect(() => {
    loadVariables()
  }, [componentName, apiPrefix])

  const loadVariables = async () => {
    try {
      setLoading(true)
      setError(null)
      // Only common-bs components are supported now
      const data = await getCommonBsComponentVariables(componentName)

      setPipelineVars(data.pipeline_vars || {})
      setValuesYaml(data.values_yaml || '')
      setOriginalValuesYaml(data.values_yaml || '')

      // Initialize form data with defaults from pipeline vars
      const initialData: Record<string, unknown> = {}

      // Add pipeline vars with defaults
      Object.keys(data.pipeline_vars || {}).forEach((key) => {
        const varDef = data.pipeline_vars[key]
        if (typeof varDef === 'object' && varDef.default !== undefined) {
          initialData[key] = varDef.default
        } else if (typeof varDef === 'string') {
          initialData[key] = varDef
        }
      })

      setFormData(initialData)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load component variables'))
    } finally {
      setLoading(false)
    }
  }

  const handleInputChange = (key: string, value: unknown) => {
    setFormData((prev) => ({
      ...prev,
      [key]: value,
    }))
  }

  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()

    // Validate required fields
    const missing: string[] = []
    Object.keys(pipelineVars).forEach((key) => {
      const varDef = pipelineVars[key]
      if (typeof varDef === 'object' && varDef.required !== false) {
        if (!formData[key] || formData[key] === '') {
          missing.push(key)
        }
      }
    })

    if (missing.length > 0) {
      setError(`Please fill in required fields: ${missing.join(', ')}`)
      return
    }

    // Combine pipeline vars with values_yaml
    const allVariables: Record<string, unknown> = { ...formData }
    if (valuesYaml) {
      allVariables.values_yaml = valuesYaml
    }

    onInstall(allVariables)
  }

  const renderInput = (
    key: string,
    _varDef: PipelineVarDef,
    value: unknown,
  ) => {
    const isPipelineVar = key in pipelineVars
    const varInfo = isPipelineVar ? pipelineVars[key] : null

    let label = key
    let description: string | null = null
    let required = false
    let inputType = 'text'

    if (isPipelineVar) {
      if (typeof varInfo === 'object' && varInfo !== null) {
        label = varInfo.description || key
        description = varInfo.description || null
        required = varInfo.required !== false
        inputType = varInfo.type || 'text'
      } else {
        label = key
      }
    }

    // Convert type to HTML input type
    if (inputType === 'number') {
      inputType = 'number'
    } else if (inputType === 'boolean') {
      const boolValue = value === true || value === 'true' || value === true
      return (
        <div key={key} className="form-group">
          <label>
            <input
              type="checkbox"
              checked={boolValue}
              onChange={(e) => handleInputChange(key, e.target.checked)}
            />
            <span>{label}</span>
            {required && <span className="required">*</span>}
          </label>
          {description && (
            <small className="form-description">{description}</small>
          )}
        </div>
      )
    }

    return (
      <div key={key} className="form-group">
        <label>
          {label}
          {required && <span className="required">*</span>}
        </label>
        <input
          type={inputType}
          value={(value as string | number | undefined) || ''}
          onChange={(e) => {
            const newValue =
              inputType === 'number'
                ? parseFloat(e.target.value) || 0
                : e.target.value
            handleInputChange(key, newValue)
          }}
          required={required}
        />
        {description && (
          <small className="form-description">{description}</small>
        )}
      </div>
    )
  }

  if (loading) {
    return (
      <div className="modal-overlay">
        <div className="modal-content" onClick={(e) => e.stopPropagation()}>
          <div className="modal-header">
            <h2>Install {componentName}</h2>
            <button className="modal-close" onClick={onClose}>
              ×
            </button>
          </div>
          <div className="modal-body">
            <div>Loading variables...</div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="modal-overlay">
      <div className="modal-content">
        <div className="modal-header">
          <h2>Install {componentName}</h2>
          <button className="modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-body">
          {error && <div className="error-message">{error}</div>}

          <form onSubmit={handleSubmit}>
            {Object.keys(pipelineVars).length > 0 && (
              <div className="form-section">
                <h3>Pipeline Variables</h3>
                {Object.keys(pipelineVars).map((key) => {
                  const varDef = pipelineVars[key]
                  const value =
                    formData[key] ||
                    (typeof varDef === 'object' ? varDef.default : varDef)
                  return renderInput(key, varDef, value)
                })}
              </div>
            )}

            {valuesYaml && (
              <div className="form-section">
                <h3>Configuration</h3>
                <div
                  className="form-group"
                  style={{
                    marginBottom: '15px',
                    border: '1px solid #ddd',
                    borderRadius: '4px',
                    padding: '10px',
                  }}
                >
                  <label
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                    }}
                  >
                    <span
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                      }}
                    >
                      <span>values.yaml</span>
                    </span>
                  </label>
                  <div style={{ marginTop: '10px' }}>
                    <YamlEditor
                      value={valuesYaml}
                      onChange={setValuesYaml}
                      originalValue={originalValuesYaml}
                      filename="values.yaml"
                      rows={20}
                    />
                    <small
                      className="form-description"
                      style={{ display: 'block', marginTop: '5px' }}
                    >
                      Edit values used for Helm installation.
                    </small>
                  </div>
                </div>
              </div>
            )}

            <div className="modal-actions">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={onClose}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-primary">
                Install
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}

export default InstallModal
