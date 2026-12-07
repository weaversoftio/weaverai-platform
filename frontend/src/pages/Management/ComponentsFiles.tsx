import React, { useState, useEffect, useCallback } from 'react'
import {
  getManagementComponents,
  getComponentFiles,
  getComponentFileContent,
  updateComponentFile,
  rolloutComponentFileChange,
  uploadComponentFile,
  deleteComponentFile,
  createNewComponent,
  deleteComponent,
} from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import type {
  CatalogComponent,
  ComponentFileEntry,
  ManagementType,
} from '@/types/domain'

interface ManagementComponent extends CatalogComponent {
  type?: string
  files?: ComponentFileEntry[]
}

interface DirEntry {
  name: string
  path: string
}

interface FileEntry extends ComponentFileEntry {
  displayName: string
}

interface Breadcrumb {
  label: string
  path: string
}

interface EditingFile {
  type: string
  name: string
  filename: string
}

const SECTION_CONFIG = [
  {
    type: 'chat',
    label: 'Chat',
    description: 'Category root: Installation/apps/chat/',
  },
  {
    type: 'code',
    label: 'Code',
    description: 'Category root: Installation/apps/code/',
  },
  {
    type: 'ui-monitoring',
    label: 'UI & Monitoring',
    description: 'Category root: Installation/apps/ui-monitoring/',
  },
  {
    type: 'automation',
    label: 'Automation',
    description: 'Category root: Installation/apps/automation/',
  },
  {
    type: 'documentation',
    label: 'Documentation',
    description: 'Category root: Installation/apps/documentation/',
  },
  {
    type: 'database',
    label: 'Database',
    description: 'Category root: Installation/apps/database/',
  },
  {
    type: 'gateway',
    label: 'Gateway',
    description: 'Category root: Installation/apps/gateway/',
  },
]

const resolveComponentType = (component: ManagementComponent) =>
  component.category || component.type

const getParentDirectory = (dirPath: string) => {
  if (!dirPath) return ''
  const parts = dirPath.split('/').filter(Boolean)
  return parts.slice(0, -1).join('/')
}

const listDirectoryEntries = (
  files: ComponentFileEntry[],
  currentDir: string,
) => {
  const prefix = currentDir ? `${currentDir}/` : ''
  const directories = new Map<string, DirEntry>()
  const directFiles: FileEntry[] = []

  files.forEach((file) => {
    const fullPath = file?.name || ''
    if (!fullPath) return
    if (prefix && !fullPath.startsWith(prefix)) return

    const remainder = prefix ? fullPath.slice(prefix.length) : fullPath
    const parts = remainder.split('/').filter(Boolean)
    if (parts.length === 0) return

    if (parts.length === 1) {
      directFiles.push({ ...file, displayName: parts[0] })
      return
    }

    const folderName = parts[0]
    const folderPath = currentDir ? `${currentDir}/${folderName}` : folderName
    if (!directories.has(folderPath)) {
      directories.set(folderPath, { name: folderName, path: folderPath })
    }
  })

  return {
    directories: Array.from(directories.values()).sort((a, b) =>
      a.name.localeCompare(b.name),
    ),
    files: directFiles.sort((a, b) =>
      a.displayName.localeCompare(b.displayName),
    ),
  }
}

const buildBreadcrumbs = (dirPath: string) => {
  const crumbs: Breadcrumb[] = [{ label: 'Root', path: '' }]
  if (!dirPath) return crumbs
  const parts = dirPath.split('/').filter(Boolean)
  let current = ''
  parts.forEach((part) => {
    current = current ? `${current}/${part}` : part
    crumbs.push({ label: part, path: current })
  })
  return crumbs
}

const ComponentsFiles = () => {
  const [components, setComponents] = useState<ManagementComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [expandedSections, setExpandedSections] = useState<
    Record<string, boolean>
  >(
    SECTION_CONFIG.reduce(
      (acc, section) => ({ ...acc, [section.type]: true }),
      {},
    ),
  )
  const [expandedComponents, setExpandedComponents] = useState<
    Record<string, boolean>
  >({})
  const [editingFile, setEditingFile] = useState<EditingFile | null>(null)
  const [editorContent, setEditorContent] = useState('')
  const [saving, setSaving] = useState(false)
  const [newComponentName, setNewComponentName] = useState<
    Record<string, string>
  >({})
  const [uploadingFor, setUploadingFor] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [componentFilesMap, setComponentFilesMap] = useState<
    Record<string, ComponentFileEntry[]>
  >({})
  const [componentFilesLoading, setComponentFilesLoading] = useState<
    Record<string, boolean>
  >({})
  const [componentFilesError, setComponentFilesError] = useState<
    Record<string, string | null>
  >({})
  const [componentDirectories, setComponentDirectories] = useState<
    Record<string, string>
  >({})

  const loadComponents = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await getManagementComponents()
      setComponents(data)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load components'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadComponents()
  }, [loadComponents])

  const loadComponentFiles = useCallback(
    async (type: ManagementType, name: string) => {
      const compKey = `${type}/${name}`
      try {
        setComponentFilesLoading((prev) => ({ ...prev, [compKey]: true }))
        setComponentFilesError((prev) => ({ ...prev, [compKey]: null }))
        const files = await getComponentFiles(type, name)
        setComponentFilesMap((prev) => ({
          ...prev,
          [compKey]: Array.isArray(files) ? files : [],
        }))
        setComponentDirectories((prev) => ({ ...prev, [compKey]: '' }))
      } catch (err) {
        setComponentFilesMap((prev) => ({ ...prev, [compKey]: [] }))
        setComponentDirectories((prev) => ({ ...prev, [compKey]: '' }))
        setComponentFilesError((prev) => ({
          ...prev,
          [compKey]: getErrorMessage(err, 'Failed to load files'),
        }))
      } finally {
        setComponentFilesLoading((prev) => ({ ...prev, [compKey]: false }))
      }
    },
    [],
  )

  const toggleSection = (type: string) => {
    setExpandedSections((prev) => ({ ...prev, [type]: !prev[type] }))
  }

  const toggleComponent = (key: string, type: ManagementType, name: string) => {
    const willExpand = !expandedComponents[key]
    setExpandedComponents((prev) => ({ ...prev, [key]: willExpand }))
    if (willExpand && !componentFilesMap[key]) {
      loadComponentFiles(type, name)
    }
  }

  const handleOpenFile = async (
    type: ManagementType,
    name: string,
    filename: string,
  ) => {
    try {
      const data = await getComponentFileContent(type, name, filename)
      setEditingFile({ type, name, filename })
      setEditorContent(data.content)
    } catch (err) {
      alert(`Failed to open file: ${getErrorMessage(err)}`)
    }
  }

  const handleSaveFile = async () => {
    if (!editingFile) return
    try {
      setSaving(true)
      await updateComponentFile(
        editingFile.type as ManagementType,
        editingFile.name,
        editingFile.filename,
        editorContent,
      )

      const filename = editingFile.filename
      const isYaml = filename.endsWith('.yaml') || filename.endsWith('.yml')
      if (isYaml) {
        const isHttpRouteFile = filename.split('/').pop() === 'httproute.yaml'
        const strategy = isHttpRouteFile ? 'httproute_only' : 'full_reinstall'
        const confirmMessage = isHttpRouteFile
          ? `Apply rollout for ${filename} now? This will re-apply only HTTPRoute resources.`
          : `Apply rollout for ${filename} now? This will uninstall and reinstall the component.`
        const shouldRollout = window.confirm(confirmMessage)

        if (shouldRollout) {
          try {
            await rolloutComponentFileChange(
              editingFile.type as ManagementType,
              editingFile.name,
              editingFile.filename,
              strategy,
            )
            alert('File saved and rollout started in background.')
          } catch (rolloutErr) {
            alert(
              `File saved, but rollout failed to start: ${getErrorMessage(rolloutErr)}`,
            )
          }
        }
      }

      setEditingFile(null)
      setEditorContent('')
      await loadComponentFiles(
        editingFile.type as ManagementType,
        editingFile.name,
      )
      await loadComponents()
    } catch (err) {
      alert(`Failed to save file: ${getErrorMessage(err)}`)
    } finally {
      setSaving(false)
    }
  }

  const handleDeleteFile = async (
    type: ManagementType,
    name: string,
    filename: string,
  ) => {
    if (
      !window.confirm(
        `Delete file "${filename}" from ${name}? This cannot be undone.`,
      )
    )
      return
    try {
      await deleteComponentFile(type, name, filename)
      await loadComponentFiles(type, name)
      await loadComponents()
    } catch (err) {
      alert(`Failed to delete file: ${getErrorMessage(err)}`)
    }
  }

  const handleFileUpload = async (
    type: ManagementType,
    name: string,
    fileList: FileList | null,
  ) => {
    if (!fileList || fileList.length === 0) return
    try {
      setUploading(true)
      for (const file of Array.from(fileList)) {
        await uploadComponentFile(type, name, file)
      }
      setUploadingFor(null)
      await loadComponentFiles(type, name)
      await loadComponents()
    } catch (err) {
      alert(`Failed to upload file: ${getErrorMessage(err)}`)
    } finally {
      setUploading(false)
    }
  }

  const handleCreateComponent = async (type: string) => {
    const name = newComponentName[type]?.trim()
    if (!name) return
    try {
      await createNewComponent(type as ManagementType, name)
      setNewComponentName((prev) => ({ ...prev, [type]: '' }))
      await loadComponents()
    } catch (err) {
      alert(`Failed to create component: ${getErrorMessage(err)}`)
    }
  }

  const handleDeleteComponent = async (type: ManagementType, name: string) => {
    if (
      !window.confirm(
        `Delete component "${name}" and ALL its files? This cannot be undone.`,
      )
    )
      return
    try {
      await deleteComponent(type, name)
      await loadComponents()
    } catch (err) {
      alert(`Failed to delete component: ${getErrorMessage(err)}`)
    }
  }

  const formatSize = (bytes?: number) => {
    if (!bytes) return '0 B'
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  const openDirectory = (compKey: string, path: string) => {
    setComponentDirectories((prev) => ({ ...prev, [compKey]: path }))
  }

  const goUpDirectory = (compKey: string) => {
    setComponentDirectories((prev) => ({
      ...prev,
      [compKey]: getParentDirectory(prev[compKey] || ''),
    }))
  }

  if (loading) {
    return <div className="mgmt-loading">Loading components...</div>
  }

  if (error) {
    return <div className="mgmt-status error">{error}</div>
  }

  return (
    <div>
      {SECTION_CONFIG.map((section) => {
        const sectionComponents = components.filter(
          (c) => resolveComponentType(c) === section.type,
        )
        const isExpanded = expandedSections[section.type]

        return (
          <div key={section.type} className="mgmt-section">
            <div
              className="mgmt-section-header"
              onClick={() => toggleSection(section.type)}
            >
              <div className="mgmt-section-title">
                <span
                  className={`mgmt-section-toggle${isExpanded ? ' open' : ''}`}
                >
                  &#9654;
                </span>
                {section.label}
                <span
                  style={{
                    fontWeight: 400,
                    fontSize: '13px',
                    color: 'var(--text-muted)',
                  }}
                >
                  ({sectionComponents.length})
                </span>
              </div>
            </div>

            {isExpanded && (
              <div className="mgmt-section-body">
                <div className="mgmt-add-bar">
                  <input
                    className="mgmt-add-input"
                    placeholder="New component name..."
                    value={newComponentName[section.type] || ''}
                    onChange={(e) =>
                      setNewComponentName((prev) => ({
                        ...prev,
                        [section.type]: e.target.value,
                      }))
                    }
                    onKeyDown={(e) =>
                      e.key === 'Enter' && handleCreateComponent(section.type)
                    }
                  />
                  <button
                    className="mgmt-btn primary small"
                    onClick={() => handleCreateComponent(section.type)}
                    disabled={!newComponentName[section.type]?.trim()}
                  >
                    Add Component
                  </button>
                </div>

                {sectionComponents.length === 0 ? (
                  <div className="mgmt-empty">
                    No components found in {section.description}
                  </div>
                ) : (
                  sectionComponents.map((comp: ManagementComponent) => {
                    const componentType = resolveComponentType(
                      comp,
                    ) as ManagementType
                    const compKey = `${componentType}/${comp.name}`
                    const isCompExpanded = expandedComponents[compKey]
                    const componentFiles = componentFilesMap[compKey] || []
                    const filesCount = componentFilesMap[compKey]
                      ? componentFiles.length
                      : comp.files?.length || 0
                    const currentDir = componentDirectories[compKey] || ''
                    const fileEntries = listDirectoryEntries(
                      componentFiles,
                      currentDir,
                    )
                    const breadcrumbs = buildBreadcrumbs(currentDir)
                    const isDirEmpty =
                      fileEntries.directories.length === 0 &&
                      fileEntries.files.length === 0

                    return (
                      <div key={compKey} className="mgmt-comp-card">
                        <div
                          className="mgmt-comp-header"
                          onClick={() =>
                            toggleComponent(compKey, componentType, comp.name)
                          }
                        >
                          <div>
                            <span className="mgmt-comp-name">
                              {comp.app_name || comp.name}
                            </span>
                            {comp.version && (
                              <span
                                className="mgmt-comp-meta"
                                style={{ marginLeft: 8 }}
                              >
                                v{comp.version}
                              </span>
                            )}
                          </div>
                          <div
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: 8,
                            }}
                          >
                            <span className="mgmt-comp-meta">
                              {filesCount} files
                            </span>
                            <button
                              className="mgmt-btn danger small"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleDeleteComponent(componentType, comp.name)
                              }}
                              title="Delete component"
                            >
                              Delete
                            </button>
                          </div>
                        </div>

                        {isCompExpanded && (
                          <div className="mgmt-comp-body">
                            {componentFilesLoading[compKey] ? (
                              <div className="mgmt-loading">
                                Loading files...
                              </div>
                            ) : (
                              <>
                                {componentFilesError[compKey] && (
                                  <div className="mgmt-status error">
                                    {componentFilesError[compKey]}
                                  </div>
                                )}
                                <div className="mgmt-files-manager">
                                  <div className="mgmt-files-toolbar">
                                    <div className="mgmt-files-breadcrumbs">
                                      {breadcrumbs.map((crumb, index) => (
                                        <React.Fragment
                                          key={crumb.path || 'root'}
                                        >
                                          {index > 0 && (
                                            <span className="mgmt-files-sep">
                                              /
                                            </span>
                                          )}
                                          <button
                                            className={`mgmt-files-crumb-btn${crumb.path === currentDir ? ' active' : ''}`}
                                            onClick={() =>
                                              openDirectory(compKey, crumb.path)
                                            }
                                          >
                                            {crumb.label}
                                          </button>
                                        </React.Fragment>
                                      ))}
                                    </div>
                                    <span className="mgmt-files-path">
                                      {currentDir || '/'}
                                    </span>
                                  </div>
                                  <div className="mgmt-files-list">
                                    {currentDir && (
                                      <button
                                        className="mgmt-files-row folder"
                                        onClick={() => goUpDirectory(compKey)}
                                      >
                                        <span className="mgmt-files-name">
                                          ..
                                        </span>
                                        <span className="mgmt-files-meta">
                                          Parent folder
                                        </span>
                                      </button>
                                    )}
                                    {fileEntries.directories.map((dir) => (
                                      <button
                                        key={dir.path}
                                        className="mgmt-files-row folder"
                                        onClick={() =>
                                          openDirectory(compKey, dir.path)
                                        }
                                      >
                                        <span className="mgmt-files-name">
                                          📁 {dir.name}
                                        </span>
                                        <span className="mgmt-files-meta">
                                          Folder
                                        </span>
                                      </button>
                                    ))}
                                    {fileEntries.files.map((file) => (
                                      <div
                                        key={file.name}
                                        className="mgmt-files-row"
                                      >
                                        <div
                                          style={{
                                            display: 'flex',
                                            alignItems: 'center',
                                            gap: 8,
                                          }}
                                        >
                                          {file.is_binary ? (
                                            <span className="mgmt-file-name binary">
                                              📄 {file.displayName} (binary)
                                            </span>
                                          ) : (
                                            <button
                                              className="mgmt-files-file-btn"
                                              onClick={() =>
                                                handleOpenFile(
                                                  componentType,
                                                  comp.name,
                                                  file.name,
                                                )
                                              }
                                            >
                                              📄 {file.displayName}
                                            </button>
                                          )}
                                          <span className="mgmt-file-size">
                                            {formatSize(file.size)}
                                          </span>
                                        </div>
                                        <div className="mgmt-file-actions">
                                          {!file.is_binary && (
                                            <button
                                              className="mgmt-btn small"
                                              onClick={() =>
                                                handleOpenFile(
                                                  componentType,
                                                  comp.name,
                                                  file.name,
                                                )
                                              }
                                            >
                                              Edit
                                            </button>
                                          )}
                                          <button
                                            className="mgmt-btn danger small"
                                            onClick={() =>
                                              handleDeleteFile(
                                                componentType,
                                                comp.name,
                                                file.name,
                                              )
                                            }
                                          >
                                            Delete
                                          </button>
                                        </div>
                                      </div>
                                    ))}
                                    {isDirEmpty && (
                                      <div
                                        className="mgmt-empty"
                                        style={{ padding: 12 }}
                                      >
                                        This folder is empty.
                                      </div>
                                    )}
                                  </div>
                                </div>
                              </>
                            )}

                            {uploadingFor === compKey ? (
                              <div className="mgmt-create-file-row">
                                <input
                                  type="file"
                                  multiple
                                  onChange={(e) =>
                                    handleFileUpload(
                                      componentType,
                                      comp.name,
                                      e.target.files,
                                    )
                                  }
                                  disabled={uploading}
                                  style={{ fontSize: '13px' }}
                                />
                                {uploading && (
                                  <span
                                    style={{
                                      fontSize: '13px',
                                      color: 'var(--text-muted)',
                                    }}
                                  >
                                    Uploading...
                                  </span>
                                )}
                                <button
                                  className="mgmt-btn small"
                                  onClick={() => setUploadingFor(null)}
                                  disabled={uploading}
                                >
                                  Cancel
                                </button>
                              </div>
                            ) : (
                              <div style={{ paddingTop: 8 }}>
                                <button
                                  className="mgmt-btn small"
                                  onClick={() => setUploadingFor(compKey)}
                                >
                                  + Upload File
                                </button>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })
                )}
              </div>
            )}
          </div>
        )
      })}

      {/* File Editor Modal */}
      {editingFile && (
        <div
          className="mgmt-editor-overlay"
          onClick={() => {
            setEditingFile(null)
            setEditorContent('')
          }}
        >
          <div
            className="mgmt-editor-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mgmt-editor-header">
              <h3>
                {editingFile.name} / {editingFile.filename}
              </h3>
              <button
                className="mgmt-btn small"
                onClick={() => {
                  setEditingFile(null)
                  setEditorContent('')
                }}
              >
                Close
              </button>
            </div>
            <div className="mgmt-editor-body">
              <textarea
                className="mgmt-editor-textarea"
                value={editorContent}
                onChange={(e) => setEditorContent(e.target.value)}
                spellCheck={false}
              />
            </div>
            <div className="mgmt-editor-footer">
              <button
                className="mgmt-btn"
                onClick={() => {
                  setEditingFile(null)
                  setEditorContent('')
                }}
              >
                Cancel
              </button>
              <button
                className="mgmt-btn primary"
                onClick={handleSaveFile}
                disabled={saving}
              >
                {saving ? 'Saving...' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default ComponentsFiles
