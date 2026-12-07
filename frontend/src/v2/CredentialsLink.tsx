import { useState } from 'react'
import { getErrorMessage } from '@/utils/errors'
import {
  IconArrowUpRight,
  IconCheck,
  IconKey,
  IconPencil,
  IconRotateCcw,
  IconX,
} from './icons'

export interface CredentialsState {
  credentials_url: string | null
  credentials_url_source: string | null
}

interface Props {
  /** App display name, used for the vault search when no direct link is set. */
  appName: string
  /** Vaultwarden base URL (from /api/config); empty = no search fallback. */
  vaultwardenUrl: string
  current: CredentialsState
  canEdit: boolean
  /** Persist the link (null clears the override). */
  onSave: (url: string | null) => Promise<CredentialsState>
}

const SOURCE_TEXT: Record<string, string> = {
  override: 'Direct link set here',
  catalog: 'Default from the app catalog',
}

/** "Credentials" link to Vaultwarden, with an admin-only inline editor. */
export default function CredentialsLink({
  appName,
  vaultwardenUrl,
  current,
  canEdit,
  onSave,
}: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const searchUrl = vaultwardenUrl
    ? `${vaultwardenUrl}/#/vault?search=${encodeURIComponent(appName)}`
    : null
  const href = current.credentials_url || searchUrl
  const sourceText =
    SOURCE_TEXT[current.credentials_url_source ?? ''] ??
    (searchUrl ? 'Search in Vaultwarden (no direct link set)' : 'Not set')

  const open = () => {
    setDraft(
      current.credentials_url_source === 'override'
        ? (current.credentials_url ?? '')
        : '',
    )
    setError(null)
    setEditing(true)
  }

  const save = async (value: string | null) => {
    setBusy(true)
    setError(null)
    try {
      await onSave(value)
      setEditing(false)
    } catch (err) {
      setError(getErrorMessage(err, 'Could not save the link.'))
    } finally {
      setBusy(false)
    }
  }

  const trimmed = draft.trim()
  const looksValid = /^https:\/\/\S+$/i.test(trimmed)

  return (
    <>
      {href && (
        <a
          className="v2-btn"
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          title="Find this app's login in Vaultwarden"
        >
          <IconKey />
          Credentials
          <IconArrowUpRight size={14} />
        </a>
      )}
      {canEdit && (
        <button
          type="button"
          className="v2-btn v2-btn-icon"
          onClick={open}
          aria-label="Edit credentials link"
          title="Edit credentials link"
        >
          <IconPencil />
        </button>
      )}
      {editing && (
        <div
          className="v2-credentials-panel"
          role="group"
          aria-label="Credentials link editor"
        >
          <label htmlFor="v2-credentials-input">Credentials link</label>
          <input
            id="v2-credentials-input"
            type="url"
            value={draft}
            placeholder="https://vaultwarden…/#/vault?itemId=…&action=view"
            onChange={(e) => setDraft(e.target.value)}
            disabled={busy}
            autoFocus
          />
          <p className="v2-credentials-hint">
            Currently: {sourceText}. Paste the address of the item from
            Vaultwarden. It opens in a new tab for people who can see that item.
          </p>
          {error && (
            <div className="error-message" role="alert">
              {error}
            </div>
          )}
          <div className="v2-credentials-actions">
            <button
              type="button"
              className="v2-btn v2-btn-sm v2-btn-primary"
              onClick={() => save(trimmed || null)}
              disabled={busy || (trimmed !== '' && !looksValid)}
            >
              <IconCheck size={14} />
              {busy ? 'Saving…' : 'Save'}
            </button>
            {looksValid ? (
              <a
                className="v2-btn v2-btn-sm"
                href={trimmed}
                target="_blank"
                rel="noopener noreferrer"
              >
                Test
                <IconArrowUpRight size={14} />
              </a>
            ) : (
              <span
                className="v2-btn v2-btn-sm v2-btn-disabled"
                aria-disabled="true"
              >
                Test
                <IconArrowUpRight size={14} />
              </span>
            )}
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={() => save(null)}
              disabled={busy || current.credentials_url_source !== 'override'}
            >
              <IconRotateCcw size={14} />
              Reset to default
            </button>
            <button
              type="button"
              className="v2-btn v2-btn-sm"
              onClick={() => setEditing(false)}
              disabled={busy}
            >
              <IconX size={14} />
              Cancel
            </button>
          </div>
        </div>
      )}
    </>
  )
}
