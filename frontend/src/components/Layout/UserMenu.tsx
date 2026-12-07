import { useTranslation } from 'react-i18next'
import { useEffect, useRef, useState } from 'react'
import { useTheme } from '../../contexts/ThemeContext'
import UiVersionSwitch from './UiVersionSwitch'
import { initialsOf } from './initials'
import './UserMenu.css'

interface Props {
  name: string
  email?: string | null
  roleLabel: string
  showManagement: boolean
  hasUpdateBadge: boolean
  onReleaseNotes: () => void
  onFeedback: () => void
  onManagement: () => void
  onLogout: () => void
}

/** Top-bar avatar: name, role and the account-level actions in one dropdown. */
const UserMenu = ({
  name,
  email,
  roleLabel,
  showManagement,
  hasUpdateBadge,
  onReleaseNotes,
  onFeedback,
  onManagement,
  onLogout,
}: Props) => {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const { mode, cycleMode } = useTheme()
  const themeLabel = {
    system: t('shell.account.themeSystem'),
    light: t('shell.account.themeLight'),
    dark: t('shell.account.themeDark'),
  }

  useEffect(() => {
    if (!open) return undefined
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  // Run an action and close the menu (theme stays open so the change is visible).
  const act = (fn: () => void) => () => {
    setOpen(false)
    fn()
  }

  return (
    <div className="user-menu" ref={rootRef}>
      <button
        type="button"
        className="user-menu-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('shell.account.menuLabel', { name, role: roleLabel })}
        title={t('shell.account.menuTitle', { name, role: roleLabel })}
        onClick={() => setOpen((v) => !v)}
      >
        {initialsOf(name)}
        {hasUpdateBadge && <span className="topbar-badge-dot" />}
      </button>
      {open && (
        <div className="user-menu-panel" role="menu">
          <div className="user-menu-head">
            <div className="user-menu-head-row">
              <div className="user-menu-name" dir="auto">
                {name}
              </div>
              <span className="user-menu-role">{roleLabel}</span>
            </div>
            {email && email !== name && (
              <div className="user-menu-email" dir="auto">
                {email}
              </div>
            )}
          </div>
          <div className="user-menu-sep" />
          <button
            type="button"
            role="menuitem"
            className="user-menu-item"
            onClick={cycleMode}
          >
            <span>{t('shell.account.theme')}</span>
            <span className="user-menu-value">{themeLabel[mode]}</span>
          </button>
          <div className="user-menu-item user-menu-item-static">
            <span>{t('shell.account.design')}</span>
            <UiVersionSwitch />
          </div>
          <button
            type="button"
            role="menuitem"
            className="user-menu-item"
            onClick={act(onReleaseNotes)}
          >
            <span>{t('shell.account.whatsNew')}</span>
            {hasUpdateBadge && (
              <span className="user-menu-new">
                {t('shell.account.newBadge')}
              </span>
            )}
          </button>
          <button
            type="button"
            role="menuitem"
            className="user-menu-item"
            onClick={act(onFeedback)}
          >
            <span>{t('shell.account.sendFeedback')}</span>
          </button>
          {showManagement && (
            <button
              type="button"
              role="menuitem"
              className="user-menu-item"
              onClick={act(onManagement)}
            >
              <span>{t('shell.account.management')}</span>
            </button>
          )}
          <div className="user-menu-sep" />
          <button
            type="button"
            role="menuitem"
            className="user-menu-item user-menu-danger"
            onClick={act(onLogout)}
          >
            <span>{t('shell.account.logOut')}</span>
          </button>
        </div>
      )}
    </div>
  )
}

export default UserMenu
