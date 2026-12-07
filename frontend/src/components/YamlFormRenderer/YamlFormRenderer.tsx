import { inferFieldType, type FieldType } from '../../utils/yamlFormUtils'
import './YamlFormRenderer.css'

export type YamlValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | YamlValue[]
  | Record<string, unknown>

export type YamlChangeHandler = (path: string, value: YamlValue) => void

interface YamlFormRendererProps {
  data: YamlValue
  onChange: YamlChangeHandler
  path?: string
}

interface ObjectRendererProps {
  data: Record<string, unknown>
  onChange: YamlChangeHandler
  path: string
}

interface ArrayRendererProps {
  data: YamlValue[]
  onChange: YamlChangeHandler
  path: string
}

interface PrimitiveRendererProps {
  data: string | number | boolean | null
  onChange: YamlChangeHandler
  path: string
  type: FieldType
}

const YamlFormRenderer = ({
  data,
  onChange,
  path = '',
}: YamlFormRendererProps) => {
  if (data === null || data === undefined) {
    return (
      <div className="yaml-form-field">
        <input
          type="text"
          value=""
          placeholder="null"
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
            const value = e.target.value === '' ? null : e.target.value
            onChange(path, value)
          }}
        />
      </div>
    )
  }

  const type = inferFieldType(data)

  // Handle objects
  if (type === 'object') {
    return (
      <ObjectRenderer
        data={data as Record<string, unknown>}
        onChange={onChange}
        path={path}
      />
    )
  }

  // Handle arrays
  if (type === 'array') {
    return (
      <ArrayRenderer
        data={data as YamlValue[]}
        onChange={onChange}
        path={path}
      />
    )
  }

  // Handle primitives
  return (
    <PrimitiveRenderer
      data={data as string | number | boolean | null}
      onChange={onChange}
      path={path}
      type={type}
    />
  )
}

const ObjectRenderer = ({ data, onChange, path }: ObjectRendererProps) => {
  const keys = Object.keys(data || {})

  const handleDelete = () => {
    if (path) {
      // Use special marker to indicate deletion
      onChange(path, '__DELETE__')
    }
  }

  const handleAddProperty = () => {
    const newKey = `newProperty${keys.length + 1}`
    const newData: Record<string, unknown> = { ...data, [newKey]: '' }
    onChange(path || '', newData)
  }

  if (keys.length === 0) {
    return (
      <div className="yaml-form-object">
        <div className="yaml-form-object-header">
          <span className="yaml-form-type-icon">{'{}'}</span>
          <span className="yaml-form-label">{path || 'root'}</span>
          {path && (
            <button
              type="button"
              className="yaml-form-delete-btn"
              onClick={handleDelete}
              title="Delete object"
            >
              🗑️
            </button>
          )}
          <button
            type="button"
            className="yaml-form-add-btn"
            onClick={handleAddProperty}
            title="Add property"
          >
            +
          </button>
        </div>
        <div className="yaml-form-object-content">
          <div className="yaml-form-empty">Empty object</div>
        </div>
      </div>
    )
  }

  // Check if this is a root-level object (no path)
  const isRoot = !path

  return (
    <div
      className={`yaml-form-object ${isRoot ? 'yaml-form-root-object' : ''}`}
    >
      {path && (
        <div className="yaml-form-object-header">
          <span className="yaml-form-type-icon">{'{}'}</span>
          <span className="yaml-form-label">{path}</span>
          <button
            type="button"
            className="yaml-form-delete-btn"
            onClick={handleDelete}
            title="Delete object"
          >
            <svg viewBox="0 0 16 16" fill="currentColor">
              <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
            </svg>
          </button>
          <button
            type="button"
            className="yaml-form-add-btn"
            onClick={handleAddProperty}
            title="Add property"
          >
            +
          </button>
        </div>
      )}
      {!path && keys.length > 0 && (
        <button
          type="button"
          className="yaml-form-add-btn yaml-form-root-add-btn"
          onClick={handleAddProperty}
          title="Add property"
        >
          +
        </button>
      )}
      <div className="yaml-form-object-content">
        {keys.map((key) => {
          const fullPath = path ? `${path}.${key}` : key
          const isFirstLevel = !path
          return (
            <div
              key={key}
              className={`yaml-form-field-wrapper ${isFirstLevel ? 'yaml-form-first-level' : ''}`}
            >
              <YamlFormRenderer
                data={data[key] as YamlValue}
                onChange={onChange}
                path={fullPath}
              />
            </div>
          )
        })}
      </div>
    </div>
  )
}

const ArrayRenderer = ({ data, onChange, path }: ArrayRendererProps) => {
  const handleAddItem = () => {
    const newArray: YamlValue[] = [...(data || []), null]
    onChange(path, newArray)
  }

  const handleRemoveItem = (index: number) => {
    // Remove item from array
    const newArray = data.filter((_, i) => i !== index)
    onChange(path, newArray)
  }

  const handleItemChange = (index: number, value: YamlValue) => {
    const newArray = [...data]
    newArray[index] = value
    onChange(path, newArray)
  }

  const handleDelete = () => {
    if (path) {
      // Use special marker to indicate deletion
      onChange(path, '__DELETE__')
    }
  }

  // Check if this is a root-level array (no path)
  const isRoot = !path

  if (!Array.isArray(data) || data.length === 0) {
    return (
      <div
        className={`yaml-form-array ${isRoot ? 'yaml-form-root-array' : ''}`}
      >
        <div className="yaml-form-array-header">
          <span className="yaml-form-type-icon">[]</span>
          <span className="yaml-form-label">{path || 'Array'}</span>
          {path && (
            <button
              type="button"
              className="yaml-form-delete-btn"
              onClick={handleDelete}
              title="Delete array"
            >
              <svg viewBox="0 0 16 16" fill="currentColor">
                <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
              </svg>
            </button>
          )}
          <button
            type="button"
            className="yaml-form-add-btn"
            onClick={handleAddItem}
            title="Add item"
          >
            +
          </button>
        </div>
        <div className="yaml-form-array-content">
          <div className="yaml-form-empty">Empty array</div>
        </div>
      </div>
    )
  }

  return (
    <div className="yaml-form-array">
      <div className="yaml-form-array-header">
        <span className="yaml-form-type-icon">[]</span>
        <span className="yaml-form-label">{path || 'Array'}</span>
        {path && (
          <button
            type="button"
            className="yaml-form-delete-btn"
            onClick={handleDelete}
            title="Delete array"
          >
            <svg viewBox="0 0 16 16" fill="currentColor">
              <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
            </svg>
          </button>
        )}
        <button
          type="button"
          className="yaml-form-add-btn"
          onClick={handleAddItem}
          title="Add item"
        >
          +
        </button>
      </div>
      <div className="yaml-form-array-content">
        {data.map((item, index) => {
          const itemPath = `${path}[${index}]`
          return (
            <div key={index} className="yaml-form-array-item">
              <div className="yaml-form-array-item-header">
                <span className="yaml-form-array-index">{index + 1}</span>
                <div className="yaml-form-array-connector"></div>
                <button
                  type="button"
                  className="yaml-form-remove-btn"
                  onClick={() => handleRemoveItem(index)}
                  title="Remove item"
                >
                  <svg viewBox="0 0 16 16" fill="currentColor">
                    <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
                  </svg>
                </button>
              </div>
              <div className="yaml-form-array-item-content">
                <YamlFormRenderer
                  data={item}
                  onChange={(_itemPath: string, value: YamlValue) =>
                    handleItemChange(index, value)
                  }
                  path={itemPath}
                />
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

const PrimitiveRenderer = ({
  data,
  onChange,
  path,
  type,
}: PrimitiveRendererProps) => {
  const displayPath = path.split('.').pop() || path

  const handleDelete = () => {
    onChange(path, undefined)
  }

  const getTypeIcon = () => {
    if (type === 'string') return 'T'
    if (type === 'number') return '#'
    if (type === 'boolean') return '✓'
    if (data === null) return '🚫'
    return '•'
  }

  if (type === 'boolean') {
    return (
      <div className="yaml-form-field">
        <div className="yaml-form-field-header">
          <span className="yaml-form-type-icon">{getTypeIcon()}</span>
          <span className="yaml-form-label">{displayPath}</span>
          <button
            type="button"
            className="yaml-form-delete-btn"
            onClick={handleDelete}
            title="Delete field"
          >
            <svg viewBox="0 0 16 16" fill="currentColor">
              <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
            </svg>
          </button>
        </div>
        <div className="yaml-form-boolean-toggle">
          <button
            type="button"
            className={`yaml-form-boolean-btn ${data === true || data === 'true' ? 'active' : ''}`}
            onClick={() => onChange(path, true)}
          >
            true
          </button>
          <button
            type="button"
            className={`yaml-form-boolean-btn ${data === false || data === 'false' ? 'active' : ''}`}
            onClick={() => onChange(path, false)}
          >
            false
          </button>
        </div>
      </div>
    )
  }

  if (data === null) {
    return (
      <div className="yaml-form-field">
        <div className="yaml-form-field-header">
          <span className="yaml-form-type-icon">🚫</span>
          <span className="yaml-form-label">{displayPath}</span>
          <button
            type="button"
            className="yaml-form-delete-btn"
            onClick={handleDelete}
            title="Delete field"
          >
            <svg viewBox="0 0 16 16" fill="currentColor">
              <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
            </svg>
          </button>
        </div>
        <button
          type="button"
          className="yaml-form-null-btn"
          onClick={() => onChange(path, null)}
        >
          null
        </button>
      </div>
    )
  }

  if (type === 'number') {
    return (
      <div className="yaml-form-field">
        <div className="yaml-form-field-header">
          <span className="yaml-form-type-icon">#</span>
          <span className="yaml-form-label">{displayPath}</span>
          <button
            type="button"
            className="yaml-form-delete-btn"
            onClick={handleDelete}
            title="Delete field"
          >
            <svg viewBox="0 0 16 16" fill="currentColor">
              <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
            </svg>
          </button>
        </div>
        <input
          type="number"
          className="yaml-form-input"
          value={data === null || data === undefined ? '' : (data as number)}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
            const value =
              e.target.value === '' ? null : parseFloat(e.target.value)
            onChange(path, value === null || isNaN(value) ? null : value)
          }}
        />
      </div>
    )
  }

  // String or other types
  return (
    <div className="yaml-form-field">
      <div className="yaml-form-field-header">
        <span className="yaml-form-type-icon">T</span>
        <span className="yaml-form-label">{displayPath}</span>
        <button
          type="button"
          className="yaml-form-delete-btn"
          onClick={handleDelete}
          title="Delete field"
        >
          <svg viewBox="0 0 16 16" fill="currentColor">
            <path d="M11 1.75V3h2.25a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1 0-1.5H5V1.75C5 .784 5.784 0 6.75 0h2.5C10.216 0 11 .784 11 1.75ZM4.496 6.675l.084 1.65a.25.25 0 0 0 .249.225h5.342a.25.25 0 0 0 .249-.225l.084-1.65A.75.75 0 0 1 11 6.5h1c.399 0 .735.317.75.716l.004.147v7.25A1.75 1.75 0 0 1 11.004 16H4.996A1.75 1.75 0 0 1 3.25 14.613V7.363c0-.399.316-.735.715-.75l.147-.004H5a.75.75 0 0 1 .496.675ZM6.5 9a.75.75 0 0 0-.75.75v3.5a.75.75 0 0 0 1.5 0v-3.5A.75.75 0 0 0 6.5 9Zm3.25-.75a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5a.75.75 0 0 1 .75-.75Z" />
          </svg>
        </button>
      </div>
      <input
        type="text"
        className="yaml-form-input"
        value={data === null || data === undefined ? '' : String(data)}
        onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
          onChange(path, e.target.value === '' ? null : e.target.value)
        }
      />
    </div>
  )
}

export default YamlFormRenderer
