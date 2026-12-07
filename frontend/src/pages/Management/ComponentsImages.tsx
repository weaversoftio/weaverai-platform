import { useState, useEffect, useCallback, useRef } from 'react'
import {
  getManagementComponents,
  scanComponentImages,
  pushImageToRegistry,
  previewImageUpdate,
  applyImageUpdate,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type { CatalogComponent, ManagementType } from '@/types/domain'

interface ManagementComponent extends CatalogComponent {
  type?: string
}

interface ImageRef {
  repository: string
  tag: string
  file: string
  yaml_path: string
  [key: string]: unknown
}

interface DiffLine {
  line: number
  old: string
  new: string
}

interface ImagePreview {
  changed?: boolean
  file?: string
  yaml_path?: string
  old_tag?: string
  new_tag?: string
  diff: DiffLine[]
  message?: string
  [key: string]: unknown
}

interface StatusMessage {
  type: string
  text: string
}

const CATEGORY_OPTIONS = [
  { key: 'chat', label: 'Chat' },
  { key: 'code', label: 'Code' },
  { key: 'ui-monitoring', label: 'UI & Monitoring' },
  { key: 'automation', label: 'Automation' },
  { key: 'documentation', label: 'Documentation' },
  { key: 'database', label: 'Database' },
]

const resolveComponentType = (component: ManagementComponent) =>
  component.category || component.type

const ComponentsImages = () => {
  const [components, setComponents] = useState<ManagementComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [selectedComponent, setSelectedComponent] = useState<{
    type: string
    name: string
  } | null>(null)
  const [images, setImages] = useState<ImageRef[]>([])
  const [scanning, setScanning] = useState(false)
  const [selectedImage, setSelectedImage] = useState<ImageRef | null>(null)

  // Upload state
  const [tarFile, setTarFile] = useState<File | null>(null)
  const [newTag, setNewTag] = useState('')
  const [pushing, setPushing] = useState(false)
  const [, setPushResult] = useState<unknown>(null)

  // Preview state
  const [preview, setPreview] = useState<ImagePreview | null>(null)
  const [loadingPreview, setLoadingPreview] = useState(false)

  // Apply state
  const [applying, setApplying] = useState(false)
  const [, setApplyResult] = useState<unknown>(null)

  const [statusMessage, setStatusMessage] = useState<StatusMessage | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const loadComponents = useCallback(async () => {
    try {
      setLoading(true)
      const data = await getManagementComponents()
      setComponents(data)
    } catch (err) {
      setStatusMessage({
        type: 'error',
        text: getErrorMessage(err, 'Failed to load components'),
      })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadComponents()
  }, [loadComponents])

  const handleComponentSelect = async (value: string) => {
    if (!value) {
      setSelectedComponent(null)
      setImages([])
      setSelectedImage(null)
      resetUploadState()
      return
    }

    const [type, name] = value.split('/')
    setSelectedComponent({ type, name })
    setSelectedImage(null)
    resetUploadState()

    try {
      setScanning(true)
      setImages([])
      const data = await scanComponentImages(type as ManagementType, name)
      setImages(data)
      if (data.length === 0) {
        setStatusMessage({
          type: 'info',
          text: 'No image references found in YAML files for this component.',
        })
      } else {
        setStatusMessage(null)
      }
    } catch (err) {
      setStatusMessage({
        type: 'error',
        text: getErrorMessage(err, 'Failed to scan images'),
      })
    } finally {
      setScanning(false)
    }
  }

  const resetUploadState = () => {
    setTarFile(null)
    setNewTag('')
    setPushing(false)
    setPushResult(null)
    setPreview(null)
    setLoadingPreview(false)
    setApplying(false)
    setApplyResult(null)
    setStatusMessage(null)
    if (fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  const handleImageSelect = (img: ImageRef) => {
    setSelectedImage(img)
    setNewTag('')
    setPushResult(null)
    setPreview(null)
    setApplyResult(null)
    setStatusMessage(null)
  }

  const handlePushImage = async () => {
    if (!tarFile || !selectedImage || !newTag.trim()) return

    try {
      setPushing(true)
      setPushResult(null)
      setStatusMessage(null)

      const formData = new FormData()
      formData.append('file', tarFile)
      formData.append('repository', selectedImage.repository)
      formData.append('tag', newTag.trim())

      const result = await pushImageToRegistry(formData)
      setPushResult(result)
      setStatusMessage({
        type: 'success',
        text: `Image pushed successfully to ${selectedImage.repository}:${newTag.trim()}`,
      })

      // Auto-generate preview
      await handlePreview()
    } catch (err) {
      const errorMsg = getErrorMessage(err, 'Failed to push image')
      setPushResult({ success: false, error: errorMsg })
      setStatusMessage({ type: 'error', text: `Push failed: ${errorMsg}` })
    } finally {
      setPushing(false)
    }
  }

  const handlePreview = async () => {
    if (!selectedComponent || !selectedImage || !newTag.trim()) return

    try {
      setLoadingPreview(true)
      setPreview(null)

      const data = await previewImageUpdate(
        selectedComponent.type as ManagementType,
        selectedComponent.name,
        {
          file: selectedImage.file,
          yaml_path: selectedImage.yaml_path,
          old_tag: selectedImage.tag,
          new_tag: newTag.trim(),
        },
      )
      setPreview(data)
    } catch (err) {
      setStatusMessage({
        type: 'error',
        text: getErrorMessage(err, 'Failed to generate preview'),
      })
    } finally {
      setLoadingPreview(false)
    }
  }

  const handleApply = async () => {
    if (!selectedComponent || !selectedImage || !newTag.trim()) return
    if (
      !window.confirm(
        `Apply tag change from "${selectedImage.tag}" to "${newTag.trim()}" in ${selectedImage.file}?`,
      )
    )
      return

    try {
      setApplying(true)
      setApplyResult(null)

      const result = await applyImageUpdate(
        selectedComponent.type as ManagementType,
        selectedComponent.name,
        {
          file: selectedImage.file,
          yaml_path: selectedImage.yaml_path,
          old_tag: selectedImage.tag,
          new_tag: newTag.trim(),
        },
      )
      setApplyResult(result)

      if (result.success) {
        setStatusMessage({ type: 'success', text: result.message })
        // Refresh images list
        const data = await scanComponentImages(
          selectedComponent.type as ManagementType,
          selectedComponent.name,
        )
        setImages(data)
        setSelectedImage(null)
        setPreview(null)
      } else {
        setStatusMessage({ type: 'error', text: result.message })
      }
    } catch (err) {
      setStatusMessage({
        type: 'error',
        text: getErrorMessage(err, 'Failed to apply update'),
      })
    } finally {
      setApplying(false)
    }
  }

  if (loading) {
    return <div className="mgmt-loading">Loading components...</div>
  }

  return (
    <div>
      {/* Component selector */}
      <div className="mgmt-images-select">
        <label className="mgmt-form-label">Component:</label>
        <select
          className="mgmt-select"
          value={
            selectedComponent
              ? `${selectedComponent.type}/${selectedComponent.name}`
              : ''
          }
          onChange={(e) => handleComponentSelect(e.target.value)}
        >
          <option value="">Select a component...</option>
          {CATEGORY_OPTIONS.map((group) => (
            <optgroup key={group.key} label={group.label}>
              {components
                .filter(
                  (component) => resolveComponentType(component) === group.key,
                )
                .map((component) => (
                  <option
                    key={`${resolveComponentType(component)}/${component.name}`}
                    value={`${resolveComponentType(component)}/${component.name}`}
                  >
                    {component.app_name || component.name}{' '}
                    {component.version ? `(v${component.version})` : ''}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
        {scanning && (
          <span style={{ color: 'var(--text-muted)', fontSize: '13px' }}>
            Scanning YAML files...
          </span>
        )}
      </div>

      {/* Status message */}
      {statusMessage && (
        <div className={`mgmt-status ${statusMessage.type}`}>
          {statusMessage.text}
        </div>
      )}

      {/* Images list */}
      {images.length > 0 && (
        <div className="mgmt-images-list">
          <h4
            style={{
              margin: '0 0 10px 0',
              fontSize: '14px',
              color: 'var(--text-secondary)',
            }}
          >
            Found {images.length} image reference
            {images.length !== 1 ? 's' : ''}:
          </h4>
          {images.map((img, idx) => (
            <div
              key={idx}
              className={`mgmt-image-item${selectedImage === img ? ' selected' : ''}`}
              onClick={() => handleImageSelect(img)}
              style={{ cursor: 'pointer' }}
            >
              <input
                type="radio"
                checked={selectedImage === img}
                onChange={() => handleImageSelect(img)}
                style={{ flexShrink: 0 }}
              />
              <div style={{ flex: 1 }}>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    flexWrap: 'wrap',
                  }}
                >
                  <span className="mgmt-image-repo">{img.repository}</span>
                  <span className="mgmt-image-tag">{img.tag}</span>
                </div>
                <div style={{ display: 'flex', gap: 12, marginTop: 4 }}>
                  <span className="mgmt-image-file">File: {img.file}</span>
                  <span className="mgmt-image-path">Path: {img.yaml_path}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Upload + Update form */}
      {selectedImage && (
        <div className="mgmt-upload-form">
          <h4>Update Image: {selectedImage.repository}</h4>
          <p
            style={{
              margin: '0 0 16px 0',
              fontSize: '13px',
              color: 'var(--text-secondary)',
            }}
          >
            Current tag: <strong>{selectedImage.tag}</strong> in{' '}
            <code>{selectedImage.file}</code>
          </p>

          <div className="mgmt-form-row">
            <span className="mgmt-form-label">Docker Image (.tar):</span>
            <input
              ref={fileInputRef}
              type="file"
              accept=".tar,.tar.gz,.tgz"
              onChange={(e) => setTarFile(e.target.files?.[0] || null)}
              style={{ fontSize: '13px' }}
            />
          </div>

          <div className="mgmt-form-row">
            <span className="mgmt-form-label">New Tag:</span>
            <input
              className="mgmt-form-input"
              type="text"
              placeholder="e.g. 3.148.0"
              value={newTag}
              onChange={(e) => setNewTag(e.target.value)}
              style={{ maxWidth: 300 }}
            />
          </div>

          <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
            <button
              className="mgmt-btn primary"
              onClick={handlePushImage}
              disabled={!tarFile || !newTag.trim() || pushing}
            >
              {pushing ? 'Pushing to Registry...' : 'Push Image to Registry'}
            </button>
            <button
              className="mgmt-btn"
              onClick={handlePreview}
              disabled={!newTag.trim() || loadingPreview}
            >
              {loadingPreview ? 'Loading...' : 'Preview Tag Change'}
            </button>
          </div>
        </div>
      )}

      {/* Diff preview */}
      {preview && preview.changed && (
        <div className="mgmt-diff-preview">
          <h4>Proposed Change in {preview.file}</h4>
          <p
            style={{
              margin: '0 0 12px 0',
              fontSize: '13px',
              color: 'var(--text-secondary)',
            }}
          >
            Path: <code>{preview.yaml_path}</code> &mdash; Tag:{' '}
            <strong>{preview.old_tag}</strong> &rarr;{' '}
            <strong>{preview.new_tag}</strong>
          </p>
          {preview.diff.map((d, idx) => (
            <div key={idx}>
              <div className="mgmt-diff-line old">
                <span className="mgmt-diff-line-num">{d.line}</span>- {d.old}
              </div>
              <div className="mgmt-diff-line new">
                <span className="mgmt-diff-line-num">{d.line}</span>+ {d.new}
              </div>
            </div>
          ))}

          <div style={{ marginTop: 16, display: 'flex', gap: 8 }}>
            <button
              className="mgmt-btn primary"
              onClick={handleApply}
              disabled={applying}
            >
              {applying ? 'Applying...' : 'Approve & Apply Change'}
            </button>
            <button className="mgmt-btn" onClick={() => setPreview(null)}>
              Dismiss
            </button>
          </div>
        </div>
      )}

      {preview && !preview.changed && (
        <div className="mgmt-status info">
          {preview.message || 'No changes detected.'}
        </div>
      )}
    </div>
  )
}

export default ComponentsImages
