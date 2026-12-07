import { useState, useMemo } from 'react'
import { previewAppsBundle, applyAppsBundle } from '../../services/api'
import { getErrorMessage } from '@/utils/errors'
import './AppsBundleForm.css'

interface AppsBundleComponent {
  path: string
  has_image_tar?: boolean
  has_pipeline?: boolean
  chart_tgz_files?: string[]
}

interface AppsBundleManifest {
  bundle_name: string
  created_at: string
  components?: AppsBundleComponent[]
}

interface AppsBundlePreview {
  manifest: AppsBundleManifest
  [key: string]: unknown
}

interface AppsBundleFormProps {
  compact?: boolean
}

const defaultPathsSelected = (
  manifest: AppsBundleManifest | null | undefined,
): Record<string, boolean> => {
  const comps = manifest?.components || []
  const o: Record<string, boolean> = {}
  comps.forEach((c: AppsBundleComponent) => {
    if (c.path) o[c.path] = true
  })
  return o
}

const AppsBundleForm = ({ compact = false }: AppsBundleFormProps) => {
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<AppsBundlePreview | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [selectedPaths, setSelectedPaths] = useState<Record<string, boolean>>(
    {},
  )
  const [registryHost, setRegistryHost] = useState('')
  const [registryUser, setRegistryUser] = useState('')
  const [registryPassword, setRegistryPassword] = useState('')
  const [destTlsVerify, setDestTlsVerify] = useState(true)
  const [oldRegistry, setOldRegistry] = useState('weaverai-registry.local')
  const [pushImages, setPushImages] = useState(true)
  const [syncCatalog, setSyncCatalog] = useState(true)
  const [rewriteImages, setRewriteImages] = useState(true)
  const [busy, setBusy] = useState(false)
  const [applyResult, setApplyResult] = useState<Record<
    string,
    unknown
  > | null>(null)
  const [applyError, setApplyError] = useState<string | null>(null)

  const manifest = preview?.manifest

  const togglePath = (path: string) => {
    setSelectedPaths((prev) => ({ ...prev, [path]: !prev[path] }))
  }

  const selectAllPaths = () => {
    if (!manifest?.components) return
    setSelectedPaths(defaultPathsSelected(manifest))
  }

  const handlePreview = async () => {
    if (!file) {
      setPreviewError('Choose an AppsBundle .tar.gz file first.')
      return
    }
    setPreviewError(null)
    setBusy(true)
    setPreview(null)
    setApplyResult(null)
    try {
      const data = await previewAppsBundle(file)
      setPreview(data)
      setSelectedPaths(defaultPathsSelected(data.manifest))
    } catch (err) {
      setPreviewError(getErrorMessage(err, 'Preview failed'))
    } finally {
      setBusy(false)
    }
  }

  const selectedPathsList = useMemo(() => {
    if (!manifest?.components) return undefined
    const paths = Object.entries(selectedPaths)
      .filter(([, v]) => v)
      .map(([k]) => k)
    if (paths.length === manifest.components.length) return undefined
    return paths
  }, [manifest, selectedPaths])

  const handleApply = async () => {
    if (!file) {
      setApplyError('Choose a bundle file.')
      return
    }
    if (!registryHost.trim()) {
      setApplyError(
        'Registry host is required (used for image push and YAML rewrite).',
      )
      return
    }
    setApplyError(null)
    setBusy(true)
    setApplyResult(null)
    try {
      const data = await applyAppsBundle(file, {
        registryHost: registryHost.trim(),
        registryUser: registryUser.trim(),
        registryPassword,
        destTlsVerify,
        oldRegistryPrefix: oldRegistry.trim() || 'weaverai-registry.local',
        pushImages,
        syncCatalog,
        rewriteImages,
        selectedPaths: selectedPathsList,
      })
      setApplyResult(data)
    } catch (err) {
      setApplyError(getErrorMessage(err, 'Apply failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className={`apps-bundle-form ${compact ? 'apps-bundle-form--compact' : ''}`}
    >
      <div className="apps-bundle-form__card">
        <h3 className="apps-bundle-form__title">Apps bundle</h3>
        <p className="apps-bundle-form__hint">
          Upload <code>AppsBundle.tar.gz</code>. Preview detects components;
          apply pushes images, syncs catalog files, and can rewrite registry
          prefixes in YAML.
        </p>

        <div className="apps-bundle-form__row">
          <label className="apps-bundle-form__label">Bundle archive</label>
          <input
            type="file"
            accept=".tar.gz,.tgz,.gz"
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
              setFile(e.target.files?.[0] || null)
              setPreview(null)
              setApplyResult(null)
            }}
          />
        </div>

        <div className="apps-bundle-form__actions">
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={handlePreview}
          >
            {busy ? 'Working…' : 'Preview manifest'}
          </button>
        </div>
      </div>

      {previewError && (
        <div className="apps-bundle-form__error">{previewError}</div>
      )}

      {manifest && (
        <div className="apps-bundle-form__card apps-bundle-form__manifest">
          <div className="apps-bundle-form__manifest-head">
            <div className="apps-bundle-form__manifest-title">
              <strong>{manifest.bundle_name}</strong>
              <span className="apps-bundle-form__muted">
                {manifest.created_at}
              </span>
            </div>
            <button type="button" className="btn-link" onClick={selectAllPaths}>
              Select all
            </button>
          </div>
          <ul className="apps-bundle-form__component-list">
            {(manifest.components || []).map((c: AppsBundleComponent) => (
              <li key={c.path} className="apps-bundle-form__component-card">
                <label>
                  <input
                    type="checkbox"
                    checked={!!selectedPaths[c.path]}
                    onChange={() => togglePath(c.path)}
                  />
                  <span className="apps-bundle-form__path">{c.path}</span>
                  <span className="apps-bundle-form__tags">
                    {c.has_image_tar && <span className="tag">images</span>}
                    {c.has_pipeline && <span className="tag">pipeline</span>}
                    {(c.chart_tgz_files || []).length > 0 && (
                      <span className="tag">chart</span>
                    )}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="apps-bundle-form__card">
        <h4 className="apps-bundle-form__subtitle">Target registry</h4>
        <div className="apps-bundle-form__grid">
          <div>
            <label className="apps-bundle-form__label">Registry host</label>
            <input
              type="text"
              value={registryHost}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setRegistryHost(e.target.value)
              }
              placeholder="registry.example.com:5000"
            />
          </div>
          <div>
            <label className="apps-bundle-form__label">
              Username (optional)
            </label>
            <input
              type="text"
              value={registryUser}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setRegistryUser(e.target.value)
              }
              autoComplete="off"
            />
          </div>
          <div>
            <label className="apps-bundle-form__label">
              Password (optional)
            </label>
            <input
              type="password"
              value={registryPassword}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setRegistryPassword(e.target.value)
              }
              autoComplete="new-password"
            />
          </div>
          <div>
            <label className="apps-bundle-form__label">
              Replace registry prefix in YAML
            </label>
            <input
              type="text"
              value={oldRegistry}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setOldRegistry(e.target.value)
              }
            />
          </div>
        </div>

        <div className="apps-bundle-form__checks">
          <label>
            <input
              type="checkbox"
              checked={destTlsVerify}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setDestTlsVerify(e.target.checked)
              }
            />
            Verify TLS when pushing (disable for plain HTTP / self-signed)
          </label>
          <label>
            <input
              type="checkbox"
              checked={pushImages}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setPushImages(e.target.checked)
              }
            />
            Push image.tar payloads
          </label>
          <label>
            <input
              type="checkbox"
              checked={syncCatalog}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setSyncCatalog(e.target.checked)
              }
            />
            Sync charts/YAML into catalog
          </label>
          <label>
            <input
              type="checkbox"
              checked={rewriteImages}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setRewriteImages(e.target.checked)
              }
            />
            Rewrite YAML registry host (old → target host)
          </label>
        </div>

        <div className="apps-bundle-form__actions apps-bundle-form__actions--sticky">
          <button
            type="button"
            className="btn-primary"
            disabled={busy}
            onClick={handleApply}
          >
            {busy ? 'Applying…' : 'Apply bundle'}
          </button>
        </div>
      </div>
      {applyError && (
        <div className="apps-bundle-form__error">{applyError}</div>
      )}
      {applyResult && (
        <pre className="apps-bundle-form__result">
          {JSON.stringify(applyResult, null, 2)}
        </pre>
      )}
    </div>
  )
}

export default AppsBundleForm
