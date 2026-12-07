import { useState, useEffect, useCallback, useRef } from 'react'
import {
  parseYamlToFormData,
  convertFormDataToYaml,
} from '../../utils/yamlFormUtils'
import YamlFormRenderer from '../YamlFormRenderer/YamlFormRenderer'
import InfoTooltip from '@/components/Tooltip/InfoTooltip'
import {
  HELP_YAML_EDITOR_MODE_TOGGLE,
  HELP_YAML_PARSE_ERROR,
} from '@/content/helpText'
import './YamlEditor.css'

interface YamlEditorProps {
  value?: string
  onChange?: (yaml: string) => void
  originalValue?: string
  onReviewChange?: (reviewed: boolean) => void
  requiresReview?: boolean
  isReviewed?: boolean
  filename?: string
  rows?: number
}

const YamlEditor = ({
  value = '',
  onChange,
  originalValue = '',
  onReviewChange,
  requiresReview = false,
  isReviewed = false,
  rows = 15,
}: YamlEditorProps) => {
  const [viewMode, setViewMode] = useState('form') // 'form' or 'yaml'
  const [formData, setFormData] = useState<Record<string, unknown> | null>(null)
  const [yamlValue, setYamlValue] = useState(value)
  const [parseError, setParseError] = useState<string | null>(null)
  const [hasChanges, setHasChanges] = useState(false)
  const isInternalUpdate = useRef(false)
  const previousValue = useRef(value)
  const isInitialMount = useRef(true)

  // Initialize form data from YAML
  useEffect(() => {
    // Skip if this is an internal update (from form changes)
    if (isInternalUpdate.current) {
      isInternalUpdate.current = false
      return
    }

    // On initial mount or when value changes from external source
    if (isInitialMount.current || value !== previousValue.current) {
      isInitialMount.current = false
      previousValue.current = value

      if (value) {
        const parsed = parseYamlToFormData(value)
        if (parsed === null) {
          // Check if it contains template variables that might cause parsing issues
          const hasTemplateVars =
            /\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/.test(value) ||
            /\{\{[^}]+\}\}/.test(value)
          if (hasTemplateVars) {
            setParseError(
              'YAML contains template variables. Please use YAML view to edit, or fix syntax errors.',
            )
          } else {
            setParseError(
              'Failed to parse YAML. Please check syntax or use YAML view.',
            )
          }
          setViewMode('yaml')
          setFormData(null)
        } else {
          setFormData(parsed)
          setParseError(null)
        }
        setYamlValue(value)
      } else {
        setFormData({})
        setYamlValue('')
      }
    }
  }, [value])

  // Check if there are changes compared to original
  useEffect(() => {
    const currentValue =
      viewMode === 'form'
        ? formData
          ? convertFormDataToYaml(formData, originalValue)
          : ''
        : yamlValue

    const changed = currentValue !== originalValue
    setHasChanges(changed)

    // Update review status if needed
    if (onReviewChange && changed !== hasChanges) {
      // Review status will be handled by parent component
    }
  }, [formData, yamlValue, originalValue, viewMode, onReviewChange])

  // Helper function to set a nested value using a path string
  const setNestedValue = useCallback(
    (obj: unknown, path: string, value: unknown): unknown => {
      if (path === '' || path === undefined) {
        return value
      }

      // Split path by dots, but preserve array indices
      type PathPart =
        { type: 'key'; value: string } | { type: 'index'; value: number }
      const parts: PathPart[] = []
      let currentPart = ''
      let bracketDepth = 0

      for (let i = 0; i < path.length; i++) {
        const char = path[i]
        if (char === '[') {
          bracketDepth++
          if (currentPart) {
            parts.push({ type: 'key', value: currentPart })
            currentPart = ''
          }
          currentPart = '['
        } else if (char === ']') {
          bracketDepth--
          const index = parseInt(currentPart.substring(1))
          parts.push({ type: 'index', value: index })
          currentPart = ''
        } else if (char === '.' && bracketDepth === 0) {
          if (currentPart) {
            parts.push({ type: 'key', value: currentPart })
            currentPart = ''
          }
        } else {
          currentPart += char
        }
      }
      if (currentPart) {
        parts.push({ type: 'key', value: currentPart })
      }

      // Navigate to the target location
      let current: unknown = obj
      for (let i = 0; i < parts.length - 1; i++) {
        const part = parts[i]
        const nextPart = parts[i + 1]

        if (part.type === 'key') {
          const currentObj = current as Record<string, unknown>
          if (
            !(part.value in currentObj) ||
            typeof currentObj[part.value] !== 'object' ||
            Array.isArray(currentObj[part.value])
          ) {
            currentObj[part.value] = nextPart.type === 'index' ? [] : {}
          }
          current = currentObj[part.value]
        } else if (part.type === 'index') {
          if (!Array.isArray(current)) {
            current = []
          }
          const currentArr = current as unknown[]
          while (currentArr.length <= part.value) {
            currentArr.push(nextPart.type === 'index' ? [] : {})
          }
          if (
            currentArr[part.value] === undefined ||
            (nextPart.type === 'index' &&
              !Array.isArray(currentArr[part.value])) ||
            (nextPart.type === 'key' &&
              (typeof currentArr[part.value] !== 'object' ||
                Array.isArray(currentArr[part.value])))
          ) {
            currentArr[part.value] = nextPart.type === 'index' ? [] : {}
          }
          current = currentArr[part.value]
        }
      }

      // Set the final value
      const lastPart = parts[parts.length - 1]
      if (lastPart.type === 'key') {
        ;(current as Record<string, unknown>)[lastPart.value] = value
      } else if (lastPart.type === 'index') {
        if (!Array.isArray(current)) {
          current = []
        }
        const currentArr = current as unknown[]
        while (currentArr.length <= lastPart.value) {
          currentArr.push(null)
        }
        currentArr[lastPart.value] = value
      }

      return obj
    },
    [],
  )

  // Handle form data changes - recursively update nested structure
  const handleFormDataChange = useCallback(
    (path: string, newValue: unknown) => {
      setFormData((prevData) => {
        // Handle deletion marker
        if (newValue === '__DELETE__') {
          const pathParts = path.split('.')
          if (pathParts.length === 1) {
            // Root level property deletion
            const newData: Record<string, unknown> = { ...prevData }
            delete newData[pathParts[0]]
            return newData
          } else {
            // Nested property deletion
            const newData = JSON.parse(JSON.stringify(prevData))
            const keyToDelete = pathParts[pathParts.length - 1]
            let current = newData
            for (let i = 0; i < pathParts.length - 1; i++) {
              if (current[pathParts[i]] === undefined) {
                return prevData // Path doesn't exist
              }
              current = current[pathParts[i]]
            }
            if (
              current &&
              typeof current === 'object' &&
              !Array.isArray(current)
            ) {
              delete current[keyToDelete]
            }
            return newData
          }
        }

        if (path === '' || path === undefined) {
          return newValue
        }

        // Deep clone the data
        const newData = JSON.parse(JSON.stringify(prevData))

        // Use helper to set nested value (modifies newData in place)
        return setNestedValue(newData, path, newValue) as Record<
          string,
          unknown
        >
      })
    },
    [setNestedValue],
  )

  // Sync form data to YAML when form data changes
  useEffect(() => {
    if (viewMode === 'form' && formData !== null) {
      const newYaml = convertFormDataToYaml(formData, originalValue)
      // Only update if YAML actually changed to prevent infinite loops
      if (newYaml !== yamlValue) {
        isInternalUpdate.current = true
        setYamlValue(newYaml)
        if (onChange) {
          onChange(newYaml)
        }
      }
    }
  }, [formData, viewMode, originalValue, onChange, yamlValue])

  // Handle YAML textarea changes
  const handleYamlChange = useCallback(
    (newYaml: string) => {
      setYamlValue(newYaml)
      if (onChange) {
        onChange(newYaml)
      }

      // Try to parse and update form data if in form mode
      if (viewMode === 'form') {
        const parsed = parseYamlToFormData(newYaml)
        if (parsed !== null) {
          setFormData(parsed)
          setParseError(null)
        } else {
          setParseError('Invalid YAML. Form view may not work correctly.')
        }
      }
    },
    [onChange, viewMode],
  )

  // Handle view mode toggle
  const handleToggleView = useCallback(() => {
    if (viewMode === 'form') {
      // Switching to YAML view - convert form data to YAML
      if (formData !== null) {
        const newYaml = convertFormDataToYaml(formData, originalValue)
        setYamlValue(newYaml)
        if (onChange) {
          onChange(newYaml)
        }
      }
      setViewMode('yaml')
    } else {
      // Switching to form view - parse YAML to form data
      const parsed = parseYamlToFormData(yamlValue)
      if (parsed === null) {
        setParseError('Failed to parse YAML. Please fix syntax errors.')
        // Don't switch if parsing fails
        return
      }
      setFormData(parsed)
      setParseError(null)
      setViewMode('form')
    }
  }, [viewMode, formData, yamlValue, originalValue, onChange])

  // Simple path-based form data update (for complex nested structures)
  const updateFormData = useCallback(
    (path: string, value: unknown) => {
      handleFormDataChange(path, value)
    },
    [handleFormDataChange],
  )

  return (
    <div className="yaml-editor">
      <div className="yaml-editor-header">
        <div className="yaml-editor-tabs">
          <button
            type="button"
            className={`yaml-editor-tab ${viewMode === 'yaml' ? 'active' : ''}`}
            onClick={() => {
              if (viewMode !== 'yaml') {
                handleToggleView()
              }
            }}
          >
            Code Editor
          </button>
          <button
            type="button"
            className={`yaml-editor-tab ${viewMode === 'form' ? 'active' : ''}`}
            onClick={() => {
              if (viewMode !== 'form') {
                handleToggleView()
              }
            }}
            disabled={formData === null && parseError !== null}
          >
            Gui Editor
          </button>
          <InfoTooltip text={HELP_YAML_EDITOR_MODE_TOGGLE} />
        </div>
        <div className="yaml-editor-header-right">
          {parseError && (
            <span className="yaml-editor-error" title={parseError}>
              ⚠️ Parse Error
              <InfoTooltip text={HELP_YAML_PARSE_ERROR} />
            </span>
          )}
          {hasChanges && !parseError && (
            <span className="yaml-editor-changed">● Modified</span>
          )}
        </div>
      </div>

      <div
        className={`yaml-editor-content ${requiresReview && !isReviewed ? 'required-not-reviewed' : ''}`}
      >
        {viewMode === 'form' ? (
          formData !== null ? (
            <div className="yaml-form-container">
              <YamlFormRenderer
                data={formData}
                onChange={updateFormData}
                path=""
              />
            </div>
          ) : (
            <div className="yaml-editor-error-message">
              <p>
                Unable to parse YAML. Please use Code Editor to fix syntax
                errors.
              </p>
              <button
                type="button"
                className="yaml-editor-toggle-btn"
                onClick={handleToggleView}
              >
                Switch to Code Editor
              </button>
            </div>
          )
        ) : (
          <textarea
            className="yaml-editor-textarea"
            value={yamlValue}
            onChange={(e) => handleYamlChange(e.target.value)}
            rows={rows}
            spellCheck={false}
            placeholder="Enter YAML content here..."
          />
        )}
      </div>

      {parseError && viewMode === 'form' && (
        <div className="yaml-editor-error-banner">{parseError}</div>
      )}
    </div>
  )
}

export default YamlEditor
