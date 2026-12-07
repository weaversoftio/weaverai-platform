import React, { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  getDatabases,
  getDatabaseStatus,
  getDatabaseDeploymentInfo,
  getDatabaseInstallationLogs,
  getDatabasePodLogs,
  getDatabasePodDescribe,
  deleteDatabasePod,
  installDatabase,
  uninstallDatabase,
  getManagementComponents,
  getComponentFiles,
  scanComponentImages,
  getComponentFileContent,
  updateComponentFile,
} from '../../services/api'
import DumpRestoreModal from '../../components/DumpRestoreModal/DumpRestoreModal'
import DumpTargetConfigPanel from '@/components/DumpTargetConfig/DumpTargetConfigPanel'
import InstallConfirmModal from '../../components/InstallConfirmModal/InstallConfirmModal'
import { useFeatures } from '../../contexts/FeaturesContext'
import { isReadOnlyRole } from '../../auth/roles'
import type {
  CatalogComponent,
  DeploymentInfo,
  Pod,
  ManagementType,
} from '../../types/domain'
import '../Cluster/Page.css'
import '../Services/Services.css'

interface FileEntry {
  name: string
  displayName?: string
  is_binary?: boolean
  size?: number
  [key: string]: unknown
}

interface DirEntry {
  name: string
  path: string
}

interface DirectoryListing {
  directories: DirEntry[]
  files: FileEntry[]
}

interface Crumb {
  label: string
  path: string
}

interface ManagementComponent {
  name: string
  type?: ManagementType
  category?: ManagementType
  [key: string]: unknown
}

interface ImageRef {
  repository: string
  tag: string
  file?: string
  yaml_path?: string
  [key: string]: unknown
}

interface SelectedPod {
  podName: string
  namespace?: string | null
  pod: Pod
}

type PodDialogView = 'details' | 'logs' | 'describe'

const normalizeName = (value?: string | null): string =>
  (value || '').toLowerCase()

const getParentDirectory = (dirPath?: string): string => {
  if (!dirPath) return ''
  const parts = dirPath.split('/').filter(Boolean)
  return parts.slice(0, -1).join('/')
}

const formatFileSize = (bytes?: number): string => {
  if (!Number.isFinite(bytes) || (bytes ?? 0) < 0) return '-'
  const size = bytes ?? 0
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

const listDirectoryEntries = (
  files: FileEntry[],
  currentDir: string,
): DirectoryListing => {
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

  const sortedDirectories = Array.from(directories.values()).sort((a, b) =>
    a.name.localeCompare(b.name),
  )
  const sortedFiles = directFiles.sort((a, b) =>
    (a.displayName || '').localeCompare(b.displayName || ''),
  )
  return { directories: sortedDirectories, files: sortedFiles }
}

const buildBreadcrumbs = (dirPath?: string): Crumb[] => {
  const crumbs: Crumb[] = [{ label: 'Root', path: '' }]
  if (!dirPath) return crumbs

  const parts = dirPath.split('/').filter(Boolean)
  let accumulated = ''
  parts.forEach((part) => {
    accumulated = accumulated ? `${accumulated}/${part}` : part
    crumbs.push({ label: part, path: accumulated })
  })
  return crumbs
}

const DatabaseAppPage = () => {
  const role = localStorage.getItem('weaverai_role')
  const isViewer = isReadOnlyRole(role)

  const navigate = useNavigate()
  const { componentName = '' } = useParams()
  const { backupEnabled } = useFeatures()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [database, setDatabase] = useState<CatalogComponent | null>(null)
  const [databaseStatus, setDatabaseStatus] = useState<CatalogComponent | null>(
    null,
  )
  const [deploymentInfo, setDeploymentInfo] = useState<
    (DeploymentInfo & { message?: string }) | null
  >(null)
  const [managementComponent, setManagementComponent] =
    useState<ManagementComponent | null>(null)
  const [imageRefs, setImageRefs] = useState<ImageRef[]>([])
  const [podLogs, setPodLogs] = useState<string | null>(null)
  const [podDescribe, setPodDescribe] = useState<string | null>(null)
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [loadingDescribe, setLoadingDescribe] = useState(false)
  const [selectedPod, setSelectedPod] = useState<SelectedPod | null>(null)
  const [podDialogView, setPodDialogView] = useState<PodDialogView>('details')
  const [actionLoading, setActionLoading] = useState(false)
  const [showDumpModal, setShowDumpModal] = useState(false)
  const [showInstallLogs, setShowInstallLogs] = useState(false)
  const [installLogsContent, setInstallLogsContent] = useState('')
  const [loadingInstallLogs, setLoadingInstallLogs] = useState(false)
  const [editingFile, setEditingFile] = useState<string | null>(null)
  const [editorContent, setEditorContent] = useState('')
  const [originalContent, setOriginalContent] = useState('')
  const [savingFile, setSavingFile] = useState(false)
  const [componentFiles, setComponentFiles] = useState<FileEntry[]>([])
  const [filesLoading, setFilesLoading] = useState(false)
  const [filesError, setFilesError] = useState<string | null>(null)
  const [currentDirectory, setCurrentDirectory] = useState('')
  const [showInstallModal, setShowInstallModal] = useState(false)
  const [showEditConfigModal, setShowEditConfigModal] = useState(false)

  const displayName = useMemo(
    () => database?.app_name || database?.name || componentName,
    [database, componentName],
  )
  const fileEntries = useMemo(
    () => listDirectoryEntries(componentFiles, currentDirectory),
    [componentFiles, currentDirectory],
  )
  const fileBreadcrumbs = useMemo(
    () => buildBreadcrumbs(currentDirectory),
    [currentDirectory],
  )

  useEffect(() => {
    if (!componentName) return
    loadPageData()
    const interval = setInterval(refreshPods, 5000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [componentName])

  const loadPageData = async () => {
    try {
      setLoading(true)
      setError(null)

      const [databases, managementComponents] = await Promise.all([
        getDatabases(),
        isViewer ? Promise.resolve([]) : getManagementComponents(),
      ])

      const selectedDatabase = databases.find(
        (item) => normalizeName(item.name) === normalizeName(componentName),
      )
      setDatabase(selectedDatabase || null)

      const selectedManagementComponent = (
        managementComponents as ManagementComponent[]
      ).find(
        (item) => normalizeName(item.name) === normalizeName(componentName),
      )
      setManagementComponent(selectedManagementComponent || null)
      if (!selectedManagementComponent) {
        setComponentFiles([])
        setCurrentDirectory('')
        setFilesError(null)
      }
      await refreshDatabaseStatus()

      await Promise.all([
        refreshPods(),
        !isViewer && selectedManagementComponent
          ? loadImages(
              selectedManagementComponent.type as ManagementType,
              selectedManagementComponent.name,
            )
          : Promise.resolve(),
        !isViewer && selectedManagementComponent
          ? loadComponentFiles(
              selectedManagementComponent.type as ManagementType,
              selectedManagementComponent.name,
            )
          : Promise.resolve(),
      ])
    } catch (err: any) {
      setError(err.response?.data?.detail || 'Failed to load database page')
    } finally {
      setLoading(false)
    }
  }

  const refreshDatabaseStatus = async () => {
    try {
      const statusData = await getDatabaseStatus(componentName)
      setDatabaseStatus(statusData)
    } catch (err: any) {
      setDatabaseStatus(null)
    }
  }

  useEffect(() => {
    if ((databaseStatus?.status || '').toLowerCase() !== 'installing') return
    const interval = setInterval(refreshDatabaseStatus, 3000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [databaseStatus?.status])

  const refreshPods = async () => {
    try {
      const data = await getDatabaseDeploymentInfo(componentName)
      setDeploymentInfo(data)
    } catch (err: any) {
      setDeploymentInfo({
        pods: [],
        message: err.response?.data?.detail || 'Failed to load pods',
      })
    }
  }

  const loadImages = async (type: ManagementType, name: string) => {
    try {
      const images = await scanComponentImages(type, name)
      setImageRefs(images || [])
    } catch (err: any) {
      setImageRefs([])
    }
  }

  const loadComponentFiles = async (type: ManagementType, name: string) => {
    try {
      setFilesLoading(true)
      setFilesError(null)
      const files = await getComponentFiles(type, name)
      const normalizedFiles = Array.isArray(files) ? files : []
      setComponentFiles(normalizedFiles)
      setCurrentDirectory('')
    } catch (err: any) {
      setComponentFiles([])
      setCurrentDirectory('')
      setFilesError(err.response?.data?.detail || 'Failed to load files')
    } finally {
      setFilesLoading(false)
    }
  }

  const handleViewLogs = async (podName: string, namespace?: string | null) => {
    setPodDialogView('logs')
    setLoadingLogs(true)
    setPodLogs(null)
    try {
      const data = await getDatabasePodLogs(
        componentName,
        podName,
        namespace,
        500,
      )
      setPodLogs(data.logs || 'No logs available')
    } catch (err: any) {
      setPodLogs(
        `Error loading logs: ${err.response?.data?.detail || err.message}`,
      )
    } finally {
      setLoadingLogs(false)
    }
  }

  const handleViewDescribe = async (
    podName: string,
    namespace?: string | null,
  ) => {
    setPodDialogView('describe')
    setLoadingDescribe(true)
    setPodDescribe(null)
    try {
      const data = await getDatabasePodDescribe(
        componentName,
        podName,
        namespace,
      )
      setPodDescribe(data.describe || 'No describe output available')
    } catch (err: any) {
      setPodDescribe(
        `Error loading describe: ${err.response?.data?.detail || err.message}`,
      )
    } finally {
      setLoadingDescribe(false)
    }
  }

  const handleDeletePod = async () => {
    if (isViewer) return
    if (!selectedPod) return
    const shouldDelete = window.confirm(`Delete pod "${selectedPod.podName}"?`)
    if (!shouldDelete) return

    try {
      await deleteDatabasePod(
        componentName,
        selectedPod.podName,
        selectedPod.namespace,
      )
      setSelectedPod(null)
      setPodDialogView('details')
      await refreshPods()
    } catch (err: any) {
      alert(
        `Failed to delete pod: ${err.response?.data?.detail || err.message}`,
      )
    }
  }

  const handleConfirmInstall = async ({
    variables,
    main_ui_route,
  }: {
    variables?: Record<string, unknown>
    main_ui_route?: string
  }) => {
    if (isViewer) return
    try {
      setActionLoading(true)
      setShowInstallModal(false)
      await installDatabase(componentName, variables, { main_ui_route })
      await refreshDatabaseStatus()
    } catch (err: any) {
      alert(err.response?.data?.detail || err.message || 'Install failed')
    } finally {
      setActionLoading(false)
    }
  }

  const handleConfirmEditConfig = async ({
    variables,
    main_ui_route,
  }: {
    variables?: Record<string, unknown>
    main_ui_route?: string
  }) => {
    if (isViewer) return
    try {
      setActionLoading(true)
      setShowEditConfigModal(false)
      await installDatabase(componentName, variables, {
        main_ui_route,
        reinstall_upgrade: true,
      })
      await refreshDatabaseStatus()
    } catch (err: any) {
      alert(err.response?.data?.detail || err.message || 'Save config failed')
    } finally {
      setActionLoading(false)
    }
  }

  const handleInstallUninstall = async () => {
    if (isViewer) return
    try {
      const latest = await getDatabaseStatus(componentName)
      const installed = (latest?.status || '').toLowerCase() === 'installed'
      if (installed) {
        const ok = window.confirm(`Uninstall "${displayName}"?`)
        if (!ok) return
        setActionLoading(true)
        await uninstallDatabase(componentName, {})
        await refreshDatabaseStatus()
      } else {
        setShowInstallModal(true)
      }
    } catch (err: any) {
      alert(err.response?.data?.detail || err.message || 'Action failed')
    } finally {
      setActionLoading(false)
    }
  }

  const handleReinstall = async () => {
    if (isViewer) return
    const ok = window.confirm(
      `Re-run the install pipeline for "${displayName}"? This upgrades the release in place (helm upgrade --install) without uninstalling.`,
    )
    if (!ok) return

    try {
      setActionLoading(true)
      await installDatabase(componentName, {}, { reinstall_upgrade: true })
      await refreshDatabaseStatus()
    } catch (err: any) {
      alert(err.response?.data?.detail || err.message || 'Reinstall failed')
    } finally {
      setActionLoading(false)
    }
  }

  const handleOpenInstallationLogs = async () => {
    try {
      setShowInstallLogs(true)
      setLoadingInstallLogs(true)
      const data = await getDatabaseInstallationLogs(componentName)
      setInstallLogsContent(data?.logs || 'No installation logs available')
    } catch (err: any) {
      setInstallLogsContent(
        `Error loading installation logs: ${err.response?.data?.detail || err.message}`,
      )
    } finally {
      setLoadingInstallLogs(false)
    }
  }

  const handleOpenFileEditor = async (filename: string) => {
    if (isViewer) return
    if (!managementComponent) return
    try {
      const componentType = (managementComponent.category ||
        managementComponent.type) as ManagementType
      const data = await getComponentFileContent(
        componentType,
        managementComponent.name,
        filename,
      )
      const content = data?.content || ''
      setEditingFile(filename)
      setEditorContent(content)
      setOriginalContent(content)
    } catch (err: any) {
      alert(`Failed to open file: ${err.response?.data?.detail || err.message}`)
    }
  }

  const handleSaveFile = async () => {
    if (isViewer) return
    if (!editingFile || !managementComponent) return
    const shouldSave = window.confirm('Save changes and return to app page?')
    if (!shouldSave) return

    try {
      setSavingFile(true)
      const componentType = (managementComponent.category ||
        managementComponent.type) as ManagementType
      await updateComponentFile(
        componentType,
        managementComponent.name,
        editingFile,
        editorContent,
      )
      setOriginalContent(editorContent)
      setEditingFile(null)
    } catch (err: any) {
      alert(`Failed to save file: ${err.response?.data?.detail || err.message}`)
    } finally {
      setSavingFile(false)
    }
  }

  const handleCancelFileEdit = () => {
    const shouldDiscard = window.confirm(
      'Discard your changes and return to app page?',
    )
    if (!shouldDiscard) return
    setEditorContent(originalContent)
    setEditingFile(null)
  }

  const getPodStatusClass = (status?: string) => {
    const statusLower = (status || '').toLowerCase()
    if (statusLower === 'running') return 'pod-status-running'
    if (statusLower === 'pending') return 'pod-status-pending'
    if (statusLower === 'failed' || statusLower === 'error')
      return 'pod-status-failed'
    if (statusLower === 'succeeded') return 'pod-status-succeeded'
    return 'pod-status-unknown'
  }

  const handleOpenDirectory = (path: string) => {
    setCurrentDirectory(path)
  }

  const handleGoUpDirectory = () => {
    setCurrentDirectory((prev) => getParentDirectory(prev))
  }

  const isCurrentDirectoryEmpty =
    fileEntries.directories.length === 0 && fileEntries.files.length === 0

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>{displayName}</h1>
        </div>
        <div className="page-content">
          <div>Loading app page...</div>
        </div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="error-message">{error}</div>
      </div>
    )
  }

  if (editingFile) {
    return (
      <div className="page-container overview-with-spacing app-page-minimal">
        <div className="page-header">
          <div className="page-header-title-row app-page-title-row">
            <button
              type="button"
              className="app-return-arrow"
              onClick={handleCancelFileEdit}
              title="Return to App Page"
              aria-label="Return to App Page"
            >
              ←
            </button>
            <h1>{displayName}</h1>
          </div>
          <p className="page-description">{editingFile}</p>
        </div>
        <div className="page-content components-content app-editor-layout">
          <textarea
            className="mgmt-editor-textarea"
            value={editorContent}
            onChange={(e) => setEditorContent(e.target.value)}
            spellCheck={false}
            style={{ minHeight: '70vh' }}
          />
          <div className="yaml-editor-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleSaveFile}
              disabled={savingFile}
            >
              {savingFile ? 'Saving...' : 'Save'}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleCancelFileEdit}
            >
              Cancel
            </button>
          </div>
        </div>
      </div>
    )
  }

  const pods = deploymentInfo?.pods || []
  const fileItems = componentFiles
  const isInstalled =
    (databaseStatus?.status || database?.status || '').toLowerCase() ===
    'installed'

  return (
    <div className="page-container overview-with-spacing app-page-minimal">
      <div className="page-header">
        <div className="page-header-title-row app-page-title-row">
          <button
            type="button"
            className="app-return-arrow"
            onClick={() => navigate(-1)}
            title="Go Back"
            aria-label="Go Back"
          >
            ←
          </button>
          <h1>{displayName}</h1>
        </div>
        <p className="page-description">
          {database?.description || 'Database app detail page.'}
        </p>
      </div>

      <div className="page-content components-content">
        <div className="components-list">
          <div className="component-card">
            <div className="component-header">
              <div className="component-title">
                <h3>Control</h3>
              </div>
            </div>
            <p className="component-description">
              {isInstalled
                ? 'Helm release is installed.'
                : 'Helm release is not installed.'}
            </p>
            <div className="deployment-info">
              <div
                className="yaml-editor-actions"
                style={{ marginTop: 0, flexWrap: 'wrap' }}
              >
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleInstallUninstall}
                  disabled={actionLoading || isViewer}
                >
                  {actionLoading && <span className="card-refresh-spinner" />}
                  {actionLoading
                    ? 'Working...'
                    : isInstalled
                      ? 'Uninstall'
                      : 'Install'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleReinstall}
                  disabled={actionLoading || isViewer}
                >
                  Reinstall
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setShowEditConfigModal(true)}
                  disabled={actionLoading || isViewer || !isInstalled}
                >
                  Edit Config
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleOpenInstallationLogs}
                >
                  Installation Logs
                </button>
                {isInstalled && backupEnabled && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setShowDumpModal(true)}
                  >
                    Dump / Restore
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="component-card">
            <div className="component-header">
              <div className="component-title">
                <h3>Pods</h3>
              </div>
            </div>
            <div className="deployment-info">
              {pods.length === 0 ? (
                <div className="no-deployment-info">
                  {deploymentInfo?.message || 'No pods found.'}
                </div>
              ) : (
                <div className="pods-list">
                  {pods.map((pod) => (
                    <div
                      key={pod.name}
                      className="pod-info-card pod-minimal-card"
                      onClick={() => {
                        setSelectedPod({
                          podName: pod.name,
                          namespace: pod.namespace,
                          pod,
                        })
                        setPodDialogView('details')
                        setPodLogs(null)
                        setPodDescribe(null)
                      }}
                    >
                      <span className="pod-name">{pod.name}</span>
                      <span
                        className={`pod-status-dot ${getPodStatusClass(pod.status)}`}
                        title={pod.status}
                      ></span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Runtime state, so it belongs next to Pods rather than the source
              files below. The panel renders its own card chrome. */}
          {isInstalled && backupEnabled && (
            <DumpTargetConfigPanel dbName={componentName} variant="card" />
          )}

          <div className="component-card">
            <div className="component-header">
              <div className="component-title">
                <h3>Files</h3>
              </div>
            </div>
            <p className="component-description">
              {isViewer
                ? 'Read-only: file edits and installs are disabled for viewer role.'
                : managementComponent
                  ? `${fileItems.length} file(s) available. Browse folders and click any text file to edit.`
                  : 'This database was not found in management files catalog.'}
            </p>
            {filesError && <div className="error-message">{filesError}</div>}
            {!isViewer && fileItems.length > 0 && (
              <div className="deployment-info">
                <div className="files-manager">
                  <div className="files-manager-toolbar">
                    <div className="files-breadcrumbs">
                      {fileBreadcrumbs.map((crumb, index) => (
                        <React.Fragment key={crumb.path || 'root'}>
                          {index > 0 && (
                            <span className="files-breadcrumb-separator">
                              /
                            </span>
                          )}
                          <button
                            type="button"
                            className={`files-breadcrumb-button ${crumb.path === currentDirectory ? 'active' : ''}`}
                            onClick={() => setCurrentDirectory(crumb.path)}
                          >
                            {crumb.label}
                          </button>
                        </React.Fragment>
                      ))}
                    </div>
                    <span className="files-manager-path">
                      {currentDirectory || '/'}
                    </span>
                  </div>
                  <div className="files-manager-list">
                    {currentDirectory && (
                      <button
                        type="button"
                        className="files-manager-row folder-row"
                        onClick={handleGoUpDirectory}
                      >
                        <span className="files-row-name">..</span>
                        <span className="files-row-meta">Parent folder</span>
                      </button>
                    )}
                    {fileEntries.directories.map((dir) => (
                      <button
                        type="button"
                        key={dir.path}
                        className="files-manager-row folder-row"
                        onClick={() => handleOpenDirectory(dir.path)}
                      >
                        <span className="files-row-name">📁 {dir.name}</span>
                        <span className="files-row-meta">Folder</span>
                      </button>
                    ))}
                    {fileEntries.files.map((file) => (
                      <div key={file.name} className="files-manager-row">
                        {file.is_binary ? (
                          <span className="files-row-name">
                            📄 {file.displayName} (binary)
                          </span>
                        ) : (
                          <button
                            type="button"
                            className="files-file-button"
                            onClick={() => handleOpenFileEditor(file.name)}
                          >
                            📄 {file.displayName}
                          </button>
                        )}
                        <span className="files-row-meta">
                          {formatFileSize(file.size)}
                        </span>
                      </div>
                    ))}
                    {isCurrentDirectoryEmpty && (
                      <div className="no-deployment-info">
                        This folder is empty.
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
            {filesLoading && (
              <div className="no-deployment-info">Loading files...</div>
            )}
          </div>

          <div className="component-card">
            <div className="component-header">
              <div className="component-title">
                <h3>Images</h3>
              </div>
            </div>
            <p className="component-description">
              {imageRefs.length > 0
                ? `${imageRefs.length} image reference(s) found from management scan.`
                : 'No image references found for this database.'}
            </p>
            {imageRefs.length > 0 && (
              <div className="deployment-info">
                <div className="pods-list">
                  {imageRefs.slice(0, 8).map((image, idx) => (
                    <div
                      key={`${image.file}-${image.yaml_path}-${idx}`}
                      className="pod-info-card"
                    >
                      <span className="pod-name">{`${image.repository}:${image.tag}`}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {selectedPod && (
        <div className="modal-overlay">
          <div className="modal-content logs-modal">
            <div className="modal-header">
              <h2>Pod: {selectedPod.podName}</h2>
              <button
                className="modal-close"
                onClick={() => {
                  setSelectedPod(null)
                  setPodDialogView('details')
                }}
              >
                x
              </button>
            </div>
            <div className="modal-body">
              {podDialogView === 'details' ? (
                <>
                  <div
                    className="pod-details"
                    style={{ display: 'grid', gap: 8 }}
                  >
                    <div>
                      <strong>Name:</strong> {selectedPod.podName}
                    </div>
                    <div>
                      <strong>Namespace:</strong> {selectedPod.namespace || '-'}
                    </div>
                    <div>
                      <strong>Status:</strong> {selectedPod.pod?.status || '-'}
                    </div>
                    <div>
                      <strong>Ready:</strong> {selectedPod.pod?.ready || '-'}
                    </div>
                    <div>
                      <strong>Restarts:</strong>{' '}
                      {selectedPod.pod?.restarts || '-'}
                    </div>
                    <div>
                      <strong>Age:</strong> {selectedPod.pod?.age || '-'}
                    </div>
                  </div>
                  <div className="yaml-editor-actions">
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() =>
                        handleViewDescribe(
                          selectedPod.podName,
                          selectedPod.namespace,
                        )
                      }
                    >
                      Describe
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() =>
                        handleViewLogs(
                          selectedPod.podName,
                          selectedPod.namespace,
                        )
                      }
                    >
                      Logs
                    </button>
                    {!isViewer && (
                      <button
                        type="button"
                        className="btn btn-danger"
                        onClick={handleDeletePod}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </>
              ) : podDialogView === 'describe' ? (
                <>
                  <button
                    type="button"
                    className="modal-back-arrow"
                    onClick={() => setPodDialogView('details')}
                  >
                    ←
                  </button>
                  {loadingDescribe ? (
                    <div className="loading-logs">Loading describe...</div>
                  ) : (
                    <pre className="pod-logs-content">
                      {podDescribe || 'No describe output available'}
                    </pre>
                  )}
                </>
              ) : (
                <>
                  <button
                    type="button"
                    className="modal-back-arrow"
                    onClick={() => setPodDialogView('details')}
                  >
                    ←
                  </button>
                  {loadingLogs ? (
                    <div className="loading-logs">Loading logs...</div>
                  ) : (
                    <pre className="pod-logs-content">
                      {podLogs || 'No logs available'}
                    </pre>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {showInstallLogs && (
        <div className="modal-overlay">
          <div className="modal-content logs-modal">
            <div className="modal-header">
              <h2>Installation Logs: {displayName}</h2>
              <button
                className="modal-close"
                onClick={() => setShowInstallLogs(false)}
              >
                x
              </button>
            </div>
            <div className="modal-body">
              {loadingInstallLogs ? (
                <div className="loading-logs">Loading installation logs...</div>
              ) : (
                <pre className="pod-logs-content">
                  {installLogsContent || 'No logs available'}
                </pre>
              )}
            </div>
          </div>
        </div>
      )}

      {backupEnabled && (
        <DumpRestoreModal
          open={showDumpModal}
          dbName={componentName}
          onClose={() => setShowDumpModal(false)}
        />
      )}
      {showInstallModal && (
        <InstallConfirmModal
          componentName={componentName}
          catalog="databases"
          onClose={() => setShowInstallModal(false)}
          onConfirm={handleConfirmInstall}
        />
      )}

      {showEditConfigModal && (
        <InstallConfirmModal
          componentName={componentName}
          catalog="databases"
          title="Edit configuration"
          submitLabel="Save"
          reinstallUpgrade
          onClose={() => setShowEditConfigModal(false)}
          onConfirm={handleConfirmEditConfig}
        />
      )}
    </div>
  )
}

export default DatabaseAppPage
