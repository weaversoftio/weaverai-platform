import React, { useEffect, useMemo, useState } from 'react'

import {
  createManagementUser,
  deleteManagementUser,
  listManagementRoles,
  listManagementUsers,
  updateManagementUser,
} from '../../services/api'
import { getAuthConfig, getMe } from '../../services/authApi'

import type { Role, User } from '@/types/domain'
import { getErrorMessage } from '@/utils/errors'

import './ManagementUsers.css'

interface UserFormModalProps {
  mode: 'create' | 'edit'
  user?: User | null
  roles: Role[]
  onClose: () => void
  onSuccess: () => void
  onError: (message: string | null) => void
}

const UserFormModal = ({
  mode,
  user,
  roles,
  onClose,
  onSuccess,
  onError,
}: UserFormModalProps) => {
  const isCreate = mode === 'create'
  const [username, setUsername] = useState(isCreate ? '' : user?.username || '')
  const [password, setPassword] = useState('')
  const [email, setEmail] = useState(isCreate ? '' : user?.email || '')
  const [role, setRole] = useState<string>(user?.role || 'viewer')
  const [isActive, setIsActive] = useState(user?.is_active ?? true)
  const [submitting, setSubmitting] = useState(false)

  const roleOptions = useMemo(
    () => roles.map((r) => ({ value: r.name, label: r.name })),
    [roles],
  )

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitting(true)
    onError(null)
    try {
      if (isCreate) {
        await createManagementUser({
          username: username.trim(),
          password,
          email: email.trim() || null,
          role,
          is_active: isActive,
        })
      } else {
        const payload: Record<string, unknown> = { role, is_active: isActive }
        if (password.trim()) {
          payload.password = password.trim()
        }
        await updateManagementUser(user!.id, payload)
      }
      onSuccess()
    } catch (err) {
      onError(
        (err as any)?.response?.data?.detail ||
          (err as any)?.message ||
          `Failed to ${isCreate ? 'create' : 'update'} user`,
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="mgmt-editor-overlay" onClick={onClose}>
      <div
        className="mgmt-editor-modal mgmt-users-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mgmt-editor-header">
          <h3>{isCreate ? 'Create user' : `Edit user: ${user?.username}`}</h3>
          <button type="button" className="mgmt-btn small" onClick={onClose}>
            Close
          </button>
        </div>
        <form className="mgmt-users-form" onSubmit={handleSubmit}>
          <div className="mgmt-editor-body">
            <label className="mgmt-users-label">
              Username
              <input
                className="mgmt-users-input"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                disabled={!isCreate}
              />
            </label>

            <label className="mgmt-users-label">
              {isCreate ? 'Password' : 'New password (optional)'}
              <input
                className="mgmt-users-input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required={isCreate}
                placeholder={
                  isCreate ? '' : 'Leave blank to keep current password'
                }
              />
            </label>

            {isCreate && (
              <label className="mgmt-users-label">
                Email (optional)
                <input
                  className="mgmt-users-input"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </label>
            )}

            {!isCreate && user?.email && (
              <div className="mgmt-users-readonly-field">
                <span className="mgmt-users-label-text">Email</span>
                <span>{user.email}</span>
              </div>
            )}

            <label className="mgmt-users-label">
              Role
              <select
                className="mgmt-users-input"
                value={role}
                onChange={(e) => setRole(e.target.value)}
              >
                {roleOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="mgmt-users-checkbox">
              <input
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
              />
              Active
            </label>
          </div>
          <div className="mgmt-editor-footer">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onClose}
            >
              Cancel
            </button>
            <button
              className="btn btn-primary"
              type="submit"
              disabled={submitting}
            >
              {submitting ? 'Saving...' : isCreate ? 'Create' : 'Save'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

interface UsersAuthConfig {
  sso_enabled: boolean
  keycloak_users_admin_url: string | null
  [key: string]: unknown
}

const ManagementUsers = () => {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [roles, setRoles] = useState<Role[]>([])
  const [users, setUsers] = useState<User[]>([])
  const [authConfig, setAuthConfig] = useState<UsersAuthConfig>({
    sso_enabled: false,
    keycloak_users_admin_url: null,
  })
  const [currentUserId, setCurrentUserId] = useState<number | null>(null)

  const [showCreateModal, setShowCreateModal] = useState(false)
  const [editingUser, setEditingUser] = useState<User | null>(null)

  const loadAll = async () => {
    setLoading(true)
    setError(null)
    try {
      const [rolesData, usersData, configData] = await Promise.all([
        listManagementRoles(),
        listManagementUsers(),
        getAuthConfig(),
      ])
      setRoles(Array.isArray(rolesData) ? rolesData : [])
      setUsers(Array.isArray(usersData) ? usersData : [])
      setAuthConfig(
        (configData as unknown as UsersAuthConfig) || {
          sso_enabled: false,
          keycloak_users_admin_url: null,
        },
      )
    } catch (e) {
      setError(
        (e as any)?.response?.data?.detail ||
          (e as any)?.message ||
          'Failed to load users',
      )
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadAll()
    getMe()
      .then((me) => {
        if (typeof me?.user?.id === 'number') {
          setCurrentUserId(me.user.id)
        }
      })
      .catch(() => {})
  }, [])

  const handleDelete = async (user: User) => {
    if (user.id === currentUserId) {
      setError('You cannot delete your own account')
      return
    }
    if (!window.confirm(`Delete user "${user.username}"?`)) return

    setError(null)
    try {
      await deleteManagementUser(user.id)
      await loadAll()
    } catch (e) {
      setError(getErrorMessage(e, 'Failed to delete user'))
    }
  }

  const handleModalSuccess = async () => {
    setShowCreateModal(false)
    setEditingUser(null)
    await loadAll()
  }

  return (
    <div className="mgmt-section">
      <p className="page-description" style={{ marginBottom: 16 }}>
        Admin-only: manage local platform users, roles, and access.
      </p>

      <div className="mgmt-users-toolbar">
        <button
          className="btn btn-primary"
          type="button"
          onClick={() => setShowCreateModal(true)}
        >
          + Create user
        </button>
        {authConfig.keycloak_users_admin_url && (
          <a
            className="btn btn-secondary"
            href={authConfig.keycloak_users_admin_url}
            target="_blank"
            rel="noopener noreferrer"
          >
            Manage Keycloak users
          </a>
        )}
      </div>

      {loading && <div>Loading...</div>}

      {!loading && error && (
        <div className="apps-bundle-form__error" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}

      {!loading && (
        <div className="mgmt-users-card">
          <div className="mgmt-users-table-wrap">
            <table className="mgmt-users-table">
              <thead>
                <tr>
                  <th>Username</th>
                  <th>Email</th>
                  <th>Role</th>
                  <th>Active</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td>{u.username}</td>
                    <td>{u.email || '—'}</td>
                    <td>{u.role}</td>
                    <td>{u.is_active ? 'Yes' : 'No'}</td>
                    <td className="mgmt-users-actions">
                      <button
                        className="btn btn-secondary"
                        type="button"
                        onClick={() => setEditingUser(u)}
                      >
                        Edit
                      </button>
                      <button
                        className="btn btn-secondary mgmt-users-delete-btn"
                        type="button"
                        onClick={() => handleDelete(u)}
                        disabled={u.id === currentUserId}
                        title={
                          u.id === currentUserId
                            ? 'You cannot delete your own account'
                            : undefined
                        }
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {users.length === 0 && (
            <div className="mgmt-users-empty">No users found.</div>
          )}
        </div>
      )}

      {showCreateModal && (
        <UserFormModal
          mode="create"
          roles={roles}
          onClose={() => setShowCreateModal(false)}
          onSuccess={handleModalSuccess}
          onError={setError}
        />
      )}

      {editingUser && (
        <UserFormModal
          mode="edit"
          user={editingUser}
          roles={roles}
          onClose={() => setEditingUser(null)}
          onSuccess={handleModalSuccess}
          onError={setError}
        />
      )}
    </div>
  )
}

export default ManagementUsers
