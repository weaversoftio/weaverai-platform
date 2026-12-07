import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { LanguageSwitcher, useLocaleScope } from '@/i18n'
import logoImage from '../../assets/logo-white.png'
import logoDarkImage from '../../assets/logo-wide-dark.png'
import { useUiLink } from './UiLinkContext'
import { useAuth } from '../../auth/AuthContext'
import { useFeatures } from '../../contexts/FeaturesContext'
import { useConfirm } from '../ConfirmDialog/ConfirmDialog'
import { useGlobalSearch } from '../../contexts/GlobalSearchContext'
import WhatsNewModal from '../WhatsNewModal/WhatsNewModal'
import UserMenu from './UserMenu'
import FeedbackDialog from '../Feedback/FeedbackDialog'
import HeaderSearch from './HeaderSearch'
import { currentUiVersion } from '../../v2/uiBase'
import AttentionBell from '../Attention/AttentionBell'
import {
  hasUnseenRelease,
  shouldAutoShowWhatsNew,
  markVersionSeen,
} from '../../utils/releaseNotes'
import type { AuthUser } from '@/types/domain'
import './TopBar.css'

function displayNameForUser(user: AuthUser | null): string | null {
  if (!user) return null
  const fromProfile =
    user.profile?.preferred_username ||
    user.profile?.email ||
    user.profile?.name
  const name = fromProfile || user.username
  return typeof name === 'string' && name.trim() ? name.trim() : null
}

const TopBar = () => {
  const { t } = useTranslation()
  const scope = useLocaleScope()
  const navigate = useNavigate()
  const { externalUiUrl } = useUiLink()
  const { logout, user, isAdmin } = useAuth()
  const { platformVersion, globalSearchEnabled } = useFeatures()
  const confirm = useConfirm()
  const { open: openGlobalSearch } = useGlobalSearch()
  const displayName = displayNameForUser(user)
  const accountEmail =
    (user?.profile?.email as string | undefined) ||
    (displayName && displayName.includes('@') ? displayName : '')
  const roleLabel = t(
    isAdmin ? 'shell.account.roleAdmin' : 'shell.account.roleViewer',
  )
  const showManagement = isAdmin
  const isV2 = currentUiVersion() === 'v2'

  const [showWhatsNew, setShowWhatsNew] = useState(false)
  const [showFeedback, setShowFeedback] = useState(false)
  const headerRef = useRef<HTMLElement>(null)
  const closeFeedback = useCallback(() => {
    setShowFeedback(false)
    // The menu dropdown unmounted when the item was clicked; return focus to its button.
    headerRef.current?.querySelector<HTMLElement>('.user-menu-btn')?.focus()
  }, [])
  const [hasUpdateBadge, setHasUpdateBadge] = useState(false)

  // When the running version differs from what the user last saw, show a badge;
  // auto-open the popup only on a real version bump (not the first-ever visit).
  useEffect(() => {
    if (!platformVersion) return
    setHasUpdateBadge(hasUnseenRelease(platformVersion))
    if (shouldAutoShowWhatsNew(platformVersion)) {
      setShowWhatsNew(true)
    }
  }, [platformVersion])

  const markReleaseSeen = () => {
    markVersionSeen(platformVersion)
    setHasUpdateBadge(false)
  }

  const openReleaseNotes = () => {
    markReleaseSeen()
    setShowWhatsNew(false)
    navigate('/release-notes')
  }

  const closeWhatsNew = () => {
    markReleaseSeen()
    setShowWhatsNew(false)
  }

  const handleLogout = async () => {
    const confirmed = await confirm({
      title: t('shell.logout.title'),
      message: t('shell.logout.message'),
      confirmLabel: t('shell.logout.confirm'),
      cancelLabel: t('shell.logout.cancel'),
      lang: scope.lang, // the dialog sits outside .layout
      dir: scope.dir,
    })
    if (!confirmed) return
    try {
      await logout()
    } catch (e) {
      // Best-effort logout; OIDC logout already redirects on success.
      console.warn('Logout failed:', e)
    }
  }

  return (
    <header className="topbar" ref={headerRef}>
      {isV2 && <div className="topbar-art" aria-hidden="true" />}
      <div className="topbar-content">
        <div className="topbar-left">
          <div className="topbar-logo">
            {isV2 && (
              <img
                src={logoDarkImage}
                alt={t('shell.topbar.logoAlt')}
                className="topbar-logo-img topbar-logo-light"
              />
            )}
            <img
              src={logoImage}
              alt={isV2 ? '' : t('shell.topbar.logoAlt')}
              className="topbar-logo-img topbar-logo-darkbg"
              style={{
                background: 'transparent',
                backgroundColor: 'transparent',
                backgroundImage: 'none',
              }}
            />
          </div>
          {isV2 && globalSearchEnabled && <HeaderSearch />}
        </div>
        <div className="topbar-right">
          {globalSearchEnabled && !isV2 && (
            <button
              className="topbar-icon-btn"
              onClick={openGlobalSearch}
              title={t('shell.topbar.searchTitle')}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
              >
                <circle
                  cx="11"
                  cy="11"
                  r="7"
                  stroke="currentColor"
                  strokeWidth="1.8"
                />
                <path
                  d="M20 20L16.5 16.5"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                />
              </svg>
            </button>
          )}
          <LanguageSwitcher className="topbar-lang" />
          <AttentionBell />
          {externalUiUrl && (
            <button
              className="topbar-icon-btn"
              onClick={() =>
                window.open(externalUiUrl, '_blank', 'noopener,noreferrer')
              }
              title={t('shell.topbar.openInNewTab')}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
              >
                <path
                  d="M14 4H20V10"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <path
                  d="M10 14L20 4"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <path
                  d="M20 14V19C20 19.5523 19.5523 20 19 20H5C4.44772 20 4 19.5523 4 19V5C4 4.44772 4.44772 4 5 4H10"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
          {displayName && (
            <UserMenu
              name={displayName}
              email={accountEmail || undefined}
              roleLabel={roleLabel}
              showManagement={showManagement}
              hasUpdateBadge={hasUpdateBadge}
              onReleaseNotes={openReleaseNotes}
              onFeedback={() => setShowFeedback(true)}
              // eslint-disable-next-line i18next/no-literal-string -- route path, not visible text
              onManagement={() => navigate('/management')}
              onLogout={handleLogout}
            />
          )}
        </div>
      </div>
      {showWhatsNew && (
        <WhatsNewModal onClose={closeWhatsNew} onViewAll={openReleaseNotes} />
      )}
      {showFeedback && (
        <FeedbackDialog
          defaultEmail={accountEmail || ''}
          onClose={closeFeedback}
        />
      )}
    </header>
  )
}

export default TopBar
