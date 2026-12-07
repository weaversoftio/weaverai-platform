import React, { useState, useEffect, useCallback } from 'react'
import {
  listRegistryCredentials,
  createRegistryCredential,
  deleteRegistryCredential,
  syncRegistryCredential,
} from '../../services/api'

const DEFAULT_NS = 'platform,gpu-operator'

interface RegistryCredentialRow {
  id: number
  name: string
  registry_host: string
  username: string
  [key: string]: unknown
}

const ManagementRegistries = () => {
  const [rows, setRows] = useState<RegistryCredentialRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [registryHost, setRegistryHost] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [tlsVerify, setTlsVerify] = useState(true)
  const [nsLine, setNsLine] = useState(DEFAULT_NS)
  const [syncLog, setSyncLog] = useState<unknown>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await listRegistryCredentials()
      setRows(data || [])
    } catch (e) {
      setError(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Failed to load',
      )
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      await createRegistryCredential({
        name,
        registry_host: registryHost,
        username,
        password,
        tls_verify: tlsVerify,
      })
      setName('')
      setRegistryHost('')
      setUsername('')
      setPassword('')
      await load()
    } catch (e) {
      setError(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Create failed',
      )
    }
  }

  const handleDelete = async (id: number) => {
    if (!window.confirm('Delete this saved credential?')) return
    try {
      await deleteRegistryCredential(id)
      await load()
    } catch (e) {
      setError(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Delete failed',
      )
    }
  }

  const handleSync = async (id: number) => {
    setSyncLog(null)
    setError(null)
    const namespaces = nsLine
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
    try {
      const res = await syncRegistryCredential(id, namespaces)
      setSyncLog(res)
    } catch (e) {
      setError(
        (e as any).response?.data?.detail ||
          (e as any).message ||
          'Sync failed',
      )
    }
  }

  return (
    <div className="mgmt-section">
      <p className="page-description" style={{ marginBottom: 16 }}>
        Store registry credentials (encrypted when{' '}
        <code>REGISTRY_CREDENTIALS_FERNET_KEY</code> is set on the backend).
        Sync creates a <code>kubernetes.io/dockerconfigjson</code> secret and
        attaches it to the <code>default</code> service account in each
        namespace.
      </p>

      {error && (
        <div className="apps-bundle-form__error" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}

      <form onSubmit={handleCreate} style={{ marginBottom: 24, maxWidth: 480 }}>
        <h3 style={{ marginTop: 0 }}>Add credential</h3>
        <div style={{ marginBottom: 8 }}>
          <label className="apps-bundle-form__label">Display name</label>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            style={{ width: '100%', padding: 6 }}
          />
        </div>
        <div style={{ marginBottom: 8 }}>
          <label className="apps-bundle-form__label">Registry host</label>
          <input
            type="text"
            value={registryHost}
            onChange={(e) => setRegistryHost(e.target.value)}
            placeholder="registry.example.com:5000"
            required
            style={{ width: '100%', padding: 6 }}
          />
        </div>
        <div style={{ marginBottom: 8 }}>
          <label className="apps-bundle-form__label">Username</label>
          <input
            type="text"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            autoComplete="off"
            style={{ width: '100%', padding: 6 }}
          />
        </div>
        <div style={{ marginBottom: 8 }}>
          <label className="apps-bundle-form__label">Password</label>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            autoComplete="new-password"
            style={{ width: '100%', padding: 6 }}
          />
        </div>
        <label style={{ display: 'block', marginBottom: 8 }}>
          <input
            type="checkbox"
            checked={tlsVerify}
            onChange={(e) => setTlsVerify(e.target.checked)}
          />
          <span style={{ marginLeft: 6 }}>
            TLS verify (informational; cluster pulls use kubelet config)
          </span>
        </label>
        <button type="submit" className="btn-primary">
          Save
        </button>
      </form>

      <div style={{ marginBottom: 12 }}>
        <label className="apps-bundle-form__label">
          Namespaces for sync (comma-separated)
        </label>
        <input
          type="text"
          value={nsLine}
          onChange={(e) => setNsLine(e.target.value)}
          style={{ width: '100%', maxWidth: 480, padding: 6 }}
        />
      </div>

      {loading ? (
        <p>Loading…</p>
      ) : (
        <table
          className="mgmt-table"
          style={{ width: '100%', maxWidth: 720, borderCollapse: 'collapse' }}
        >
          <thead>
            <tr style={{ textAlign: 'left', borderBottom: '1px solid #ddd' }}>
              <th style={{ padding: 8 }}>Name</th>
              <th style={{ padding: 8 }}>Host</th>
              <th style={{ padding: 8 }}>User</th>
              <th style={{ padding: 8 }} />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} style={{ borderBottom: '1px solid #eee' }}>
                <td style={{ padding: 8 }}>{r.name}</td>
                <td style={{ padding: 8 }}>{r.registry_host}</td>
                <td style={{ padding: 8 }}>{r.username}</td>
                <td style={{ padding: 8, whiteSpace: 'nowrap' }}>
                  <button
                    type="button"
                    className="btn-secondary"
                    style={{ marginRight: 8 }}
                    onClick={() => handleSync(r.id)}
                  >
                    Sync
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => handleDelete(r.id)}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {syncLog != null && (
        <pre
          className="apps-bundle-form__result"
          style={{ marginTop: 16, maxWidth: 720 }}
        >
          {JSON.stringify(syncLog, null, 2)}
        </pre>
      )}
    </div>
  )
}

export default ManagementRegistries
