import React, { useState, useEffect, useCallback } from 'react'
import {
  getPlatformSettings,
  updatePlatformSettings,
  testGalleryEphemeralConnection,
} from '../../services/api'
import YamlEditor from '../../components/YamlEditor/YamlEditor'

const PLACEHOLDERS = {
  bucket: 'platform-api-ephemeral',
  endpoint: 'http://garage.platform.svc:3900',
  publicEndpoint: 'https://garage-api.example.com',
  region: 'us-east-1',
  importImage: 'weaverai-registry.local/library/python-boto3:3.11-slim',
  ttlSeconds: '86400',
}

const ManagementPlatformSettings = () => {
  const [defaultNamespace, setDefaultNamespace] = useState('')
  const [ephemeralBucket, setEphemeralBucket] = useState('')
  const [ephemeralEndpoint, setEphemeralEndpoint] = useState('')
  const [ephemeralPublicEndpoint, setEphemeralPublicEndpoint] = useState('')
  const [ephemeralRegion, setEphemeralRegion] = useState('')
  const [ephemeralAccessKey, setEphemeralAccessKey] = useState('')
  const [ephemeralSecretKey, setEphemeralSecretKey] = useState('')
  const [secretConfigured, setSecretConfigured] = useState(false)

  const [importImage, setImportImage] = useState('')
  const [importPullPolicy, setImportPullPolicy] = useState('')
  const [importCpuRequest, setImportCpuRequest] = useState('')
  const [importCpuLimit, setImportCpuLimit] = useState('')
  const [importMemoryRequest, setImportMemoryRequest] = useState('')
  const [importMemoryLimit, setImportMemoryLimit] = useState('')
  const [importTtlSeconds, setImportTtlSeconds] = useState('')
  const [importPodYaml, setImportPodYaml] = useState('')
  const [importScript, setImportScript] = useState('')
  const [importDefaultScript, setImportDefaultScript] = useState('')
  const [keepOverlayCommand, setKeepOverlayCommand] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [ctrImage, setCtrImage] = useState('')
  const [ctrPullPolicy, setCtrPullPolicy] = useState('')
  const [vllmSourceImage, setVllmSourceImage] = useState('')
  const [vllmCpuSourceImage, setVllmCpuSourceImage] = useState('')
  const [ctrDefaultImage, setCtrDefaultImage] = useState('')
  const [vllmDefaultSourceImage, setVllmDefaultSourceImage] = useState('')
  const [vllmDefaultCpuSourceImage, setVllmDefaultCpuSourceImage] = useState('')

  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [saved, setSaved] = useState(false)
  const [testMessage, setTestMessage] = useState<string | null>(null)
  const [testOk, setTestOk] = useState<boolean | null>(null)
  const [error, setError] = useState<string | null>(null)

  const applySettings = useCallback(
    (data: Record<string, unknown> | null | undefined) => {
      setDefaultNamespace(String(data?.default_namespace || ''))
      setEphemeralBucket(String(data?.gallery_ephemeral_bucket || ''))
      setEphemeralEndpoint(String(data?.gallery_ephemeral_endpoint || ''))
      setEphemeralPublicEndpoint(
        String(data?.gallery_ephemeral_public_endpoint || ''),
      )
      setEphemeralRegion(String(data?.gallery_ephemeral_region || ''))
      setEphemeralAccessKey(String(data?.gallery_ephemeral_access_key || ''))
      setEphemeralSecretKey('')
      setSecretConfigured(
        Boolean(data?.gallery_ephemeral_secret_key_configured),
      )
      setImportImage(String(data?.gallery_import_image || ''))
      setImportPullPolicy(String(data?.gallery_import_image_pull_policy || ''))
      setImportCpuRequest(String(data?.gallery_import_cpu_request || ''))
      setImportCpuLimit(String(data?.gallery_import_cpu_limit || ''))
      setImportMemoryRequest(String(data?.gallery_import_memory_request || ''))
      setImportMemoryLimit(String(data?.gallery_import_memory_limit || ''))
      const ttl = data?.gallery_import_ttl_seconds
      setImportTtlSeconds(
        ttl === null || ttl === undefined || ttl === '' ? '' : String(ttl),
      )
      setImportPodYaml(String(data?.gallery_import_pod_template_yaml || ''))
      setImportScript(String(data?.gallery_import_script || ''))
      setImportDefaultScript(String(data?.gallery_import_default_script || ''))
      setKeepOverlayCommand(Boolean(data?.gallery_import_keep_overlay_command))
      setCtrImage(String(data?.gallery_ctr_image || ''))
      setCtrPullPolicy(String(data?.gallery_ctr_image_pull_policy || ''))
      setVllmSourceImage(String(data?.gallery_vllm_source_image || ''))
      setVllmCpuSourceImage(String(data?.gallery_vllm_cpu_source_image || ''))
      setCtrDefaultImage(String(data?.gallery_ctr_default_image || ''))
      setVllmDefaultSourceImage(
        String(data?.gallery_vllm_default_source_image || ''),
      )
      setVllmDefaultCpuSourceImage(
        String(data?.gallery_vllm_default_cpu_source_image || ''),
      )
    },
    [],
  )

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getPlatformSettings()
      applySettings(data)
    } catch (e) {
      setError(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Failed to load',
      )
    } finally {
      setLoading(false)
    }
  }, [applySettings])

  useEffect(() => {
    load()
  }, [load])

  const buildPayload = () => {
    const ttlTrim = importTtlSeconds.trim()
    let ttlValue: number | null | undefined
    if (ttlTrim === '') {
      ttlValue = 0 // clear → platform default 86400
    } else {
      const n = Number(ttlTrim)
      ttlValue = Number.isFinite(n) ? n : 0
    }
    const payload: Record<string, string | number | boolean | null> = {
      default_namespace: defaultNamespace,
      gallery_ephemeral_bucket: ephemeralBucket,
      gallery_ephemeral_endpoint: ephemeralEndpoint,
      gallery_ephemeral_public_endpoint: ephemeralPublicEndpoint,
      gallery_ephemeral_region: ephemeralRegion,
      gallery_ephemeral_access_key: ephemeralAccessKey,
      gallery_import_image: importImage,
      gallery_import_image_pull_policy: importPullPolicy,
      gallery_import_cpu_request: importCpuRequest,
      gallery_import_cpu_limit: importCpuLimit,
      gallery_import_memory_request: importMemoryRequest,
      gallery_import_memory_limit: importMemoryLimit,
      gallery_import_ttl_seconds: ttlValue,
      gallery_import_pod_template_yaml: importPodYaml,
      gallery_import_script: importScript,
      gallery_import_keep_overlay_command: keepOverlayCommand,
      gallery_ctr_image: ctrImage,
      gallery_ctr_image_pull_policy: ctrPullPolicy,
      gallery_vllm_source_image: vllmSourceImage,
      gallery_vllm_cpu_source_image: vllmCpuSourceImage,
    }
    if (ephemeralSecretKey.trim()) {
      payload.gallery_ephemeral_secret_key = ephemeralSecretKey.trim()
    }
    return payload
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setError(null)
    setSaved(false)
    setTestMessage(null)
    try {
      const data = await updatePlatformSettings(buildPayload() as any)
      applySettings(data)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (err) {
      setError(
        (err as any).response?.data?.detail ||
          (err as any).message ||
          'Save failed',
      )
    } finally {
      setSaving(false)
    }
  }

  const handleResetJobDefaults = () => {
    setImportImage('')
    setImportPullPolicy('')
    setImportCpuRequest('')
    setImportCpuLimit('')
    setImportMemoryRequest('')
    setImportMemoryLimit('')
    setImportTtlSeconds('')
    setImportPodYaml('')
    setImportScript('')
    setKeepOverlayCommand(false)
  }

  const handleTest = async () => {
    setTesting(true)
    setTestMessage(null)
    setTestOk(null)
    setError(null)
    try {
      const payload: Record<string, string> = {
        gallery_ephemeral_bucket: ephemeralBucket,
        gallery_ephemeral_endpoint: ephemeralEndpoint,
        gallery_ephemeral_region: ephemeralRegion,
        gallery_ephemeral_access_key: ephemeralAccessKey,
      }
      if (ephemeralSecretKey.trim()) {
        payload.gallery_ephemeral_secret_key = ephemeralSecretKey.trim()
      }
      const data = await testGalleryEphemeralConnection(payload)
      setTestOk(Boolean(data?.ok))
      setTestMessage(data?.message || (data?.ok ? 'OK' : 'Failed'))
    } catch (e) {
      setTestOk(false)
      setTestMessage(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Test connection failed',
      )
    } finally {
      setTesting(false)
    }
  }

  return (
    <div className="mgmt-section">
      <p className="page-description" style={{ marginBottom: 16 }}>
        Configure the default Kubernetes namespace used by the platform, Model
        Gallery ephemeral S3 storage, and the gallery import Job template.
      </p>

      {error && (
        <div className="apps-bundle-form__error" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}

      {loading ? (
        <p>Loading…</p>
      ) : (
        <form onSubmit={handleSave} style={{ maxWidth: 720 }}>
          <h3 style={{ marginTop: 0 }}>Default namespace</h3>

          <p
            className="apps-bundle-form__hint"
            style={{ marginBottom: 12, color: '#a15c00' }}
          >
            Changing the default namespace only affects new installs, backups,
            and dumps going forward — existing components stay in their current
            namespace.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="default-namespace"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Default namespace
          </label>
          <input
            id="default-namespace"
            className="apps-bundle-form__input"
            value={defaultNamespace}
            onChange={(e) => setDefaultNamespace(e.target.value)}
            placeholder="platform"
            required
            style={{ width: '100%', marginBottom: 24 }}
          />

          <h3>Model Gallery ephemeral storage</h3>
          <p className="apps-bundle-form__hint" style={{ marginBottom: 12 }}>
            Create the bucket and access key yourself (Garage or any
            S3-compatible store). The platform does not provision them. Paste
            the in-cluster endpoint for Jobs/API and a browser-reachable public
            endpoint for presigned uploads. The key needs put/get/delete and
            preferably PutBucketCors on this bucket only.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-bucket"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Bucket
          </label>
          <input
            id="ephemeral-bucket"
            className="apps-bundle-form__input"
            value={ephemeralBucket}
            onChange={(e) => setEphemeralBucket(e.target.value)}
            placeholder={PLACEHOLDERS.bucket}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-endpoint"
            style={{ display: 'block', marginBottom: 6 }}
          >
            In-cluster endpoint
          </label>
          <input
            id="ephemeral-endpoint"
            className="apps-bundle-form__input"
            value={ephemeralEndpoint}
            onChange={(e) => setEphemeralEndpoint(e.target.value)}
            placeholder={PLACEHOLDERS.endpoint}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-public-endpoint"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Public endpoint (browser)
          </label>
          <input
            id="ephemeral-public-endpoint"
            className="apps-bundle-form__input"
            value={ephemeralPublicEndpoint}
            onChange={(e) => setEphemeralPublicEndpoint(e.target.value)}
            placeholder={PLACEHOLDERS.publicEndpoint}
            style={{ width: '100%', marginBottom: 12 }}
          />
          <p
            className="apps-bundle-form__hint"
            style={{ marginTop: -4, marginBottom: 12 }}
          >
            Optional for local/dev — when empty, presign uses the in-cluster
            endpoint.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-region"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Region
          </label>
          <input
            id="ephemeral-region"
            className="apps-bundle-form__input"
            value={ephemeralRegion}
            onChange={(e) => setEphemeralRegion(e.target.value)}
            placeholder={PLACEHOLDERS.region}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-access-key"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Access key
          </label>
          <input
            id="ephemeral-access-key"
            className="apps-bundle-form__input"
            value={ephemeralAccessKey}
            onChange={(e) => setEphemeralAccessKey(e.target.value)}
            placeholder="Access key"
            autoComplete="off"
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="ephemeral-secret-key"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Secret key
          </label>
          <input
            id="ephemeral-secret-key"
            className="apps-bundle-form__input"
            type="password"
            value={ephemeralSecretKey}
            onChange={(e) => setEphemeralSecretKey(e.target.value)}
            placeholder={
              secretConfigured
                ? 'Leave blank to keep existing secret'
                : 'Secret key'
            }
            autoComplete="new-password"
            style={{ width: '100%', marginBottom: 16 }}
          />

          {testMessage && (
            <div
              style={{
                marginBottom: 12,
                color: testOk ? '#0a7a32' : '#b42318',
              }}
            >
              {testMessage}
            </div>
          )}

          <div style={{ marginBottom: 24 }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={testing}
              onClick={handleTest}
            >
              {testing ? 'Testing…' : 'Test connection'}
            </button>
          </div>

          <h3>Gallery import Job</h3>
          <p className="apps-bundle-form__hint" style={{ marginBottom: 12 }}>
            Customize the Kubernetes Job that pulls gallery archives from
            ephemeral S3 onto the selected node. Leave fields empty to use
            platform defaults. Air-gapped: set Image to a boto3-capable image
            (e.g. <code>python-boto3:3.11-slim</code>) with pull policy{' '}
            <code>Never</code>. The default import script never runs{' '}
            <code>pip install</code>. You can edit the script under Advanced.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-import-image"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Image
          </label>
          <input
            id="gallery-import-image"
            className="apps-bundle-form__input"
            value={importImage}
            onChange={(e) => setImportImage(e.target.value)}
            placeholder={PLACEHOLDERS.importImage}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-import-pull-policy"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Image pull policy
          </label>
          <select
            id="gallery-import-pull-policy"
            className="apps-bundle-form__input"
            value={importPullPolicy}
            onChange={(e) => setImportPullPolicy(e.target.value)}
            style={{ width: '100%', marginBottom: 12 }}
          >
            <option value="">Default (IfNotPresent)</option>
            <option value="IfNotPresent">IfNotPresent</option>
            <option value="Always">Always</option>
            <option value="Never">Never</option>
          </select>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: '1fr 1fr',
              gap: 12,
              marginBottom: 12,
            }}
          >
            <div>
              <label
                className="apps-bundle-form__label"
                htmlFor="gallery-import-cpu-request"
                style={{ display: 'block', marginBottom: 6 }}
              >
                CPU request
              </label>
              <input
                id="gallery-import-cpu-request"
                className="apps-bundle-form__input"
                value={importCpuRequest}
                onChange={(e) => setImportCpuRequest(e.target.value)}
                placeholder="e.g. 500m"
                style={{ width: '100%' }}
              />
            </div>
            <div>
              <label
                className="apps-bundle-form__label"
                htmlFor="gallery-import-cpu-limit"
                style={{ display: 'block', marginBottom: 6 }}
              >
                CPU limit
              </label>
              <input
                id="gallery-import-cpu-limit"
                className="apps-bundle-form__input"
                value={importCpuLimit}
                onChange={(e) => setImportCpuLimit(e.target.value)}
                placeholder="e.g. 2"
                style={{ width: '100%' }}
              />
            </div>
            <div>
              <label
                className="apps-bundle-form__label"
                htmlFor="gallery-import-memory-request"
                style={{ display: 'block', marginBottom: 6 }}
              >
                Memory request
              </label>
              <input
                id="gallery-import-memory-request"
                className="apps-bundle-form__input"
                value={importMemoryRequest}
                onChange={(e) => setImportMemoryRequest(e.target.value)}
                placeholder="e.g. 1Gi"
                style={{ width: '100%' }}
              />
            </div>
            <div>
              <label
                className="apps-bundle-form__label"
                htmlFor="gallery-import-memory-limit"
                style={{ display: 'block', marginBottom: 6 }}
              >
                Memory limit
              </label>
              <input
                id="gallery-import-memory-limit"
                className="apps-bundle-form__input"
                value={importMemoryLimit}
                onChange={(e) => setImportMemoryLimit(e.target.value)}
                placeholder="e.g. 4Gi"
                style={{ width: '100%' }}
              />
            </div>
          </div>

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-import-ttl"
            style={{ display: 'block', marginBottom: 6 }}
          >
            TTL seconds after finished
          </label>
          <input
            id="gallery-import-ttl"
            className="apps-bundle-form__input"
            type="number"
            min={0}
            value={importTtlSeconds}
            onChange={(e) => setImportTtlSeconds(e.target.value)}
            placeholder={PLACEHOLDERS.ttlSeconds}
            style={{ width: '100%', marginBottom: 16 }}
          />

          <button
            type="button"
            className="btn-secondary"
            onClick={() => setAdvancedOpen((o) => !o)}
            style={{ marginBottom: 12 }}
          >
            {advancedOpen ? 'Hide Advanced' : 'Advanced'}
          </button>

          {advancedOpen && (
            <div style={{ marginBottom: 16 }}>
              <p className="apps-bundle-form__hint" style={{ marginBottom: 8 }}>
                Optional pod template overlay merged into{' '}
                <code>Job.spec.template.spec</code>. Use for tolerations,
                affinity, securityContext, or extra env. Required S3/gallery env
                keys, the <code>models</code> volume, and nodeName are always
                reapplied. Command/args are reapplied unless you enable the
                checkbox below.
              </p>
              <YamlEditor
                value={importPodYaml}
                onChange={(yaml) => setImportPodYaml(yaml)}
                rows={12}
              />

              <label
                style={{
                  display: 'flex',
                  gap: 8,
                  alignItems: 'flex-start',
                  marginTop: 16,
                  marginBottom: 12,
                }}
              >
                <input
                  type="checkbox"
                  checked={keepOverlayCommand}
                  onChange={(e) => setKeepOverlayCommand(e.target.checked)}
                  style={{ marginTop: 3 }}
                />
                <span className="apps-bundle-form__hint" style={{ margin: 0 }}>
                  Keep Advanced <code>command</code>/<code>args</code> (do not
                  reapply the platform import script). Use only if your overlay
                  defines the <code>import</code> container command.
                </span>
              </label>

              <label
                className="apps-bundle-form__label"
                htmlFor="gallery-import-script"
                style={{ display: 'block', marginBottom: 6, marginTop: 8 }}
              >
                Import script (bash)
              </label>
              <p className="apps-bundle-form__hint" style={{ marginBottom: 8 }}>
                Empty = built-in air-gap-safe script (no pip). Paste a full{' '}
                <code>bash -c</code> script to override. Must use the required
                env vars (<code>S3_*</code>, <code>GALLERY_BASE</code>, etc.).
              </p>
              <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() =>
                    setImportScript(importDefaultScript || importScript)
                  }
                  disabled={!importDefaultScript}
                >
                  Load platform default
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setImportScript('')}
                >
                  Clear (use default at Job create)
                </button>
              </div>
              <textarea
                id="gallery-import-script"
                className="apps-bundle-form__input"
                value={importScript}
                onChange={(e) => setImportScript(e.target.value)}
                rows={16}
                spellCheck={false}
                placeholder={
                  importDefaultScript
                    ? 'Leave empty for platform default, or paste a custom script…'
                    : 'Custom bash script…'
                }
                style={{
                  width: '100%',
                  fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
                  fontSize: 12,
                  lineHeight: 1.4,
                }}
              />
            </div>
          )}

          <div style={{ marginBottom: 24 }}>
            <button
              type="button"
              className="btn-secondary"
              onClick={handleResetJobDefaults}
            >
              Reset Job defaults
            </button>
          </div>

          <h3>Gallery vLLM / ctr Jobs</h3>
          <p className="apps-bundle-form__hint" style={{ marginBottom: 12 }}>
            Used by model-gallery/vllm-image check and optional ctr tag before
            deploy; deploy still uses imagePullPolicy Never so source images
            must exist on the node. Leave fields empty to use env defaults.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-ctr-image"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Ctr helper image
          </label>
          <input
            id="gallery-ctr-image"
            className="apps-bundle-form__input"
            value={ctrImage}
            onChange={(e) => setCtrImage(e.target.value)}
            placeholder={ctrDefaultImage || undefined}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-ctr-pull-policy"
            style={{ display: 'block', marginBottom: 6 }}
          >
            Image pull policy
          </label>
          <select
            id="gallery-ctr-pull-policy"
            className="apps-bundle-form__input"
            value={ctrPullPolicy}
            onChange={(e) => setCtrPullPolicy(e.target.value)}
            style={{ width: '100%', marginBottom: 12 }}
          >
            <option value="">Default (IfNotPresent)</option>
            <option value="IfNotPresent">IfNotPresent</option>
            <option value="Always">Always</option>
            <option value="Never">Never</option>
          </select>
          <p
            className="apps-bundle-form__hint"
            style={{ marginTop: -4, marginBottom: 12 }}
          >
            Air-gap: preload the ctr helper image on nodes and use{' '}
            <code>Never</code>.
          </p>

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-vllm-source-image"
            style={{ display: 'block', marginBottom: 6 }}
          >
            vLLM GPU source image
          </label>
          <input
            id="gallery-vllm-source-image"
            className="apps-bundle-form__input"
            value={vllmSourceImage}
            onChange={(e) => setVllmSourceImage(e.target.value)}
            placeholder={vllmDefaultSourceImage || undefined}
            style={{ width: '100%', marginBottom: 12 }}
          />

          <label
            className="apps-bundle-form__label"
            htmlFor="gallery-vllm-cpu-source-image"
            style={{ display: 'block', marginBottom: 6 }}
          >
            vLLM CPU source image
          </label>
          <input
            id="gallery-vllm-cpu-source-image"
            className="apps-bundle-form__input"
            value={vllmCpuSourceImage}
            onChange={(e) => setVllmCpuSourceImage(e.target.value)}
            placeholder={vllmDefaultCpuSourceImage || undefined}
            style={{ width: '100%', marginBottom: 24 }}
          />

          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <button
              type="submit"
              className="btn-primary"
              disabled={saving || !defaultNamespace.trim()}
            >
              {saving ? 'Saving…' : 'Save'}
            </button>
            {saved && (
              <span style={{ color: '#0a7a32', fontSize: 14 }}>Saved</span>
            )}
          </div>
        </form>
      )}
    </div>
  )
}

export default ManagementPlatformSettings
