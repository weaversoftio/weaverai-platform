import { useState } from 'react'
import {
  installMcp,
  publishMcp,
  publishMcpExternal,
} from '../../../services/mcpApi'
import { getErrorMessage } from '@/utils/errors'
import {
  KEBAB,
  SEMVER,
  parsePublishManifestJson,
  type ParsedPublishManifest,
} from './publishManifest'
import './PublishMcpModal.css'

type InputMode = 'form' | 'import'

interface PublishMcpModalProps {
  onClose: () => void
  onPublished: () => void
}

const PublishMcpModal = ({ onClose, onPublished }: PublishMcpModalProps) => {
  const [inputMode, setInputMode] = useState<InputMode>('form')

  const [kind, setKind] = useState('http')
  const [name, setName] = useState('')
  const [version, setVersion] = useState('0.1.0')
  const [transport, setTransport] = useState('http')
  const [image, setImage] = useState('')
  const [command, setCommand] = useState('')
  const [upstreamUrl, setUpstreamUrl] = useState('')
  const [upstreamSecretRef, setUpstreamSecretRef] = useState('')
  const [tags, setTags] = useState('')
  const [publicFlag, setPublicFlag] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [importFileName, setImportFileName] = useState<string | null>(null)
  const [parsed, setParsed] = useState<Extract<
    ParsedPublishManifest,
    { ok: true }
  > | null>(null)
  const [alsoInstall, setAlsoInstall] = useState(false)
  /** After publish succeeds but install fails, allow Install-only retry (avoid 409). */
  const [publishedPendingInstall, setPublishedPendingInstall] = useState(false)

  const validateForm = () => {
    if (!KEBAB.test(name))
      return 'Name must be kebab-case (a-z, 0-9, -) and start with a letter.'
    if (!SEMVER.test(version)) return 'Version must be semver (e.g. 0.1.0).'
    if (kind !== 'external' && !image.trim()) return 'Image is required.'
    if (kind === 'stdio' && !command.trim())
      return 'Command is required for stdio.'
    if (kind === 'external' && !/^https?:\/\//.test(upstreamUrl))
      return 'Upstream URL must start with http(s)://'
    return null
  }

  const onImportFile = async (
    file: File | null,
    input?: HTMLInputElement | null,
  ) => {
    setError(null)
    setParsed(null)
    setImportFileName(null)
    setPublishedPendingInstall(false)
    if (!file) return
    setImportFileName(file.name)
    try {
      const text = await file.text()
      const result = parsePublishManifestJson(text)
      if (!result.ok) {
        setError(result.error)
        return
      }
      setParsed(result)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to read file'))
    } finally {
      // Allow re-selecting the same path after editing the file on disk.
      if (input) input.value = ''
    }
  }

  const submitForm = async (e: React.FormEvent) => {
    e.preventDefault()
    const err = validateForm()
    if (err) {
      setError(err)
      return
    }
    setError(null)
    setBusy(true)
    const tagList = tags
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
    try {
      if (kind === 'external') {
        await publishMcpExternal({
          name,
          version,
          upstream_url: upstreamUrl,
          upstream_secret_ref: upstreamSecretRef || null,
          manifest: {
            transport,
            tags: tagList,
            public: publicFlag,
            tools_introspect: true,
          },
        })
      } else {
        const manifest: Record<string, unknown> = {
          kind,
          transport,
          image,
          tags: tagList,
          public: publicFlag,
          tools_introspect: true,
        }
        if (kind === 'stdio') manifest.command = command.trim().split(/\s+/)
        await publishMcp({ name, version, manifest })
      }
      onPublished()
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Publish failed'))
    } finally {
      setBusy(false)
    }
  }

  const submitImport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!parsed) {
      setError('Choose a publish-manifest JSON file first.')
      return
    }
    setError(null)
    setBusy(true)
    try {
      if (!publishedPendingInstall) {
        if (parsed.route === 'publish-external') {
          await publishMcpExternal(parsed.payload)
        } else {
          await publishMcp(parsed.payload)
        }
      }
      if (alsoInstall || publishedPendingInstall) {
        try {
          await installMcp(parsed.preview.name)
        } catch (installErr) {
          // Entry is published — refresh list but keep modal open; next submit is install-only.
          onPublished()
          setPublishedPendingInstall(true)
          setError(getErrorMessage(installErr, 'Published, but install failed'))
          return
        }
      }
      onPublished()
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Publish failed'))
    } finally {
      setBusy(false)
    }
  }

  const importSubmitLabel = () => {
    if (busy) {
      if (publishedPendingInstall || alsoInstall) return 'Installing…'
      return 'Publishing…'
    }
    if (publishedPendingInstall) return 'Retry install'
    return 'Publish'
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className={`modal-card ${inputMode === 'import' ? 'modal-card--import' : ''}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-card-header">
          <h2>Publish MCP</h2>
          <button
            type="button"
            className="modal-close-x"
            onClick={onClose}
            aria-label="Close"
          >
            ×
          </button>
        </div>

        <label>
          Input
          <div
            className="segmented-control segmented-control--2"
            role="radiogroup"
            aria-label="Publish input mode"
          >
            {(
              [
                ['form', 'Form', 'fill fields'],
                ['import', 'Import JSON', 'publish-manifest'],
              ] as [InputMode, string, string][]
            ).map(([value, label, hint]) => (
              <button
                type="button"
                key={value}
                role="radio"
                aria-checked={inputMode === value}
                className={`segmented-option ${inputMode === value ? 'active' : ''}`}
                onClick={() => {
                  setInputMode(value)
                  setError(null)
                }}
              >
                <span className="segmented-option-label">{label}</span>
                <span className="segmented-option-hint">{hint}</span>
              </button>
            ))}
          </div>
        </label>

        {inputMode === 'form' ? (
          <form onSubmit={submitForm}>
            <label>
              Kind
              <div className="segmented-control" role="radiogroup">
                {(
                  [
                    ['http', 'HTTP', 'prebuilt image'],
                    ['stdio', 'Stdio', 'image + command'],
                    ['external', 'External', 'URL only'],
                  ] as [string, string, string][]
                ).map(([value, label, hint]) => (
                  <button
                    type="button"
                    key={value}
                    role="radio"
                    aria-checked={kind === value}
                    className={`segmented-option ${kind === value ? 'active' : ''}`}
                    onClick={() => setKind(value)}
                  >
                    <span className="segmented-option-label">{label}</span>
                    <span className="segmented-option-hint">{hint}</span>
                  </button>
                ))}
              </div>
            </label>

            <div className="form-row">
              <label>
                Name (kebab-case)
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="my-mcp"
                  required
                />
              </label>

              <label>
                Version
                <input
                  value={version}
                  onChange={(e) => setVersion(e.target.value)}
                  placeholder="0.1.0"
                  required
                />
              </label>
            </div>

            <label>
              Transport
              <select
                value={transport}
                onChange={(e) => setTransport(e.target.value)}
              >
                <option value="http">http</option>
                <option value="sse">sse</option>
              </select>
            </label>

            {kind !== 'external' && (
              <label>
                Image
                <input
                  value={image}
                  onChange={(e) => setImage(e.target.value)}
                  placeholder="ghcr.io/org/image:tag"
                  required
                />
              </label>
            )}

            {kind === 'stdio' && (
              <label>
                Command (space-separated)
                <input
                  value={command}
                  onChange={(e) => setCommand(e.target.value)}
                  placeholder="python -m my_mcp"
                  required
                />
              </label>
            )}

            {kind === 'external' && (
              <>
                <label>
                  Upstream URL
                  <input
                    value={upstreamUrl}
                    onChange={(e) => setUpstreamUrl(e.target.value)}
                    placeholder="https://example.com/mcp"
                    required
                  />
                </label>
                <label>
                  Upstream secret ref (optional, namespace/name)
                  <input
                    value={upstreamSecretRef}
                    onChange={(e) => setUpstreamSecretRef(e.target.value)}
                    placeholder="mcp-secrets/example-token"
                  />
                </label>
              </>
            )}

            <label>
              Tags (comma-separated)
              <input
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                placeholder="demo, internal"
              />
            </label>

            <label className="row toggle-row">
              <input
                type="checkbox"
                checked={publicFlag}
                onChange={(e) => setPublicFlag(e.target.checked)}
              />
              Public (viewers can call via proxy)
            </label>

            {error && (
              <div className="form-error">
                <span aria-hidden="true">⚠</span> {error}
              </div>
            )}

            <div className="modal-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={onClose}
                disabled={busy}
              >
                Cancel
              </button>
              <button type="submit" disabled={busy} className="primary-button">
                {busy ? 'Publishing…' : 'Publish'}
              </button>
            </div>
          </form>
        ) : (
          <form onSubmit={submitImport}>
            <label>
              Publish-manifest JSON
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) =>
                  onImportFile(e.target.files?.[0] ?? null, e.target)
                }
              />
            </label>

            {importFileName && (
              <div className="import-file-name">{importFileName}</div>
            )}

            {parsed && (
              <div className="import-preview" aria-live="polite">
                <div className="import-preview-title">Preview</div>
                <dl className="import-preview-grid">
                  <div>
                    <dt>Name</dt>
                    <dd>{parsed.preview.name}</dd>
                  </div>
                  <div>
                    <dt>Version</dt>
                    <dd>{parsed.preview.version}</dd>
                  </div>
                  <div>
                    <dt>Kind</dt>
                    <dd>{parsed.preview.kind}</dd>
                  </div>
                  <div>
                    <dt>Transport</dt>
                    <dd>{parsed.preview.transport}</dd>
                  </div>
                  {parsed.preview.image != null && (
                    <div className="import-preview-span">
                      <dt>Image</dt>
                      <dd className="mono">{parsed.preview.image}</dd>
                    </div>
                  )}
                  {parsed.preview.upstream_url != null && (
                    <div className="import-preview-span">
                      <dt>Upstream URL</dt>
                      <dd className="mono">{parsed.preview.upstream_url}</dd>
                    </div>
                  )}
                  <div>
                    <dt>Env entries</dt>
                    <dd>{parsed.preview.envCount}</dd>
                  </div>
                  <div>
                    <dt>Tags</dt>
                    <dd>
                      {parsed.preview.tags.length
                        ? parsed.preview.tags.join(', ')
                        : '—'}
                    </dd>
                  </div>
                </dl>
              </div>
            )}

            <p className="import-hint">
              Secrets and ConfigMaps are not created by publish — apply them
              separately (for example with kubectl apply).
              {parsed && parsed.preview.envCount > 0
                ? ' This manifest references env from Secret/ConfigMap; install will fail until those exist in the cluster.'
                : ''}
            </p>

            <label className="row toggle-row">
              <input
                type="checkbox"
                checked={alsoInstall || publishedPendingInstall}
                onChange={(e) => setAlsoInstall(e.target.checked)}
                disabled={publishedPendingInstall}
              />
              Also install after publish
            </label>

            {error && (
              <div className="form-error">
                <span aria-hidden="true">⚠</span> {error}
              </div>
            )}

            <div className="modal-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={onClose}
                disabled={busy}
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy || !parsed}
                className="primary-button"
              >
                {importSubmitLabel()}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}

export default PublishMcpModal
