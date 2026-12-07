import { useEffect, useState } from 'react'
import { LTR_ISLAND } from '@/i18n'
import { getReleaseNotes } from '../../services/api'
import { ReleaseCard } from '../../pages/ReleaseNotes/ReleaseNotesPage'
import '../../pages/ReleaseNotes/ReleaseNotes.css'
import './WhatsNewModal.css'

interface WhatsNewModalProps {
  onClose: () => void
  onViewAll?: () => void
}

// Shows the single latest release entry as a popup. The caller is responsible
// for deciding when to render it and for marking the version seen on close.
const WhatsNewModal = ({ onClose, onViewAll }: WhatsNewModalProps) => {
  const [release, setRelease] = useState<any>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    getReleaseNotes()
      .then((data: any) => {
        if (cancelled) return
        setRelease((data.releases || [])[0] || null)
      })
      .catch((err: any) => {
        if (!cancelled)
          setError(
            err.response?.data?.detail || err.message || 'Failed to load',
          )
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="modal-overlay" onClick={onClose} {...LTR_ISLAND}>
      <div
        className="modal-content whatsnew-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <h2>✨ What's New</h2>
          <button className="modal-close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="modal-body whatsnew-body">
          {loading ? (
            <div className="release-empty">Loading…</div>
          ) : error ? (
            <div className="error-message">
              <strong>Error:</strong> {error}
            </div>
          ) : release ? (
            <ReleaseCard release={release} />
          ) : (
            <div className="release-empty">No release notes available.</div>
          )}
        </div>
        <div className="modal-actions">
          {onViewAll && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onViewAll}
            >
              View all releases
            </button>
          )}
          <button type="button" className="btn btn-primary" onClick={onClose}>
            Got it
          </button>
        </div>
      </div>
    </div>
  )
}

export default WhatsNewModal
