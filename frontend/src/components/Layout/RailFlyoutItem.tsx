import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useLocaleScope } from '@/i18n'
import { SidebarIcon } from './sidebarIcons'

export interface RailLink {
  to: string
  label: string
}

interface RailFlyoutItemProps {
  sectionKey: string
  title: string
  path: string
  active: boolean
  links: RailLink[]
}

const CLOSE_DELAY_MS = 120

/**
 * One icon of the collapsed sidebar rail. Hovering or focusing it opens a panel
 * beside the rail with the section name and its sub-items, so the collapsed rail
 * does not hide where the pages are. Clicking the icon still goes to the section.
 */
const RailFlyoutItem = ({
  sectionKey,
  title,
  path,
  active,
  links,
}: RailFlyoutItemProps) => {
  const { lang, dir } = useLocaleScope()
  const rtl = dir === 'rtl'
  const navigate = useNavigate()
  const location = useLocation()
  const wrapRef = useRef<HTMLDivElement>(null)
  const closeTimer = useRef<number | undefined>(undefined)
  const [pos, setPos] = useState<{
    left?: number
    right?: number
    top?: number
    bottom?: number
    maxHeight: number
  } | null>(null)

  const cancelClose = () => window.clearTimeout(closeTimer.current)
  const close = () => {
    cancelClose()
    setPos(null)
  }
  const scheduleClose = () => {
    cancelClose()
    closeTimer.current = window.setTimeout(close, CLOSE_DELAY_MS)
  }
  const open = () => {
    cancelClose()
    const rect = wrapRef.current?.getBoundingClientRect()
    if (!rect) return
    // Anchor to the icon's top edge, or its bottom edge when it sits low on the
    // screen, so a long list grows toward the free space.
    // In RTL the rail is on the right edge: open toward the left of the icon.
    const side = rtl
      ? { right: window.innerWidth - rect.left }
      : { left: rect.right }
    const low = rect.top > window.innerHeight / 2
    setPos(
      low
        ? {
            ...side,
            bottom: window.innerHeight - rect.bottom,
            maxHeight: rect.bottom - 12,
          }
        : {
            ...side,
            top: rect.top,
            maxHeight: window.innerHeight - rect.top - 12,
          },
    )
  }

  useEffect(() => {
    close()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname])
  useEffect(() => () => window.clearTimeout(closeTimer.current), [])

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      close()
    } else if (
      event.target === event.currentTarget.firstElementChild &&
      (event.key === 'Enter' || event.key === ' ')
    ) {
      event.preventDefault()
      close()
      navigate(path)
    }
  }

  return (
    <div
      ref={wrapRef}
      className="rail-item"
      onMouseEnter={open}
      onMouseLeave={scheduleClose}
      onFocus={open}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          scheduleClose()
        }
      }}
      onKeyDown={onKeyDown}
    >
      <div
        className={`nav-section-badge${active ? ' active' : ''}`}
        role="button"
        tabIndex={0}
        aria-label={title}
        aria-haspopup={links.length > 0 ? 'true' : undefined}
        aria-expanded={links.length > 0 ? pos !== null : undefined}
        onClick={() => {
          close()
          navigate(path)
        }}
      >
        <SidebarIcon name={sectionKey} />
      </div>
      {pos && (
        <div
          className="rail-flyout"
          role="group"
          dir={dir}
          lang={lang}
          aria-label={title}
          style={{
            left: pos.left,
            right: pos.right,
            top: pos.top,
            bottom: pos.bottom,
            maxHeight: pos.maxHeight,
          }}
        >
          <div className="rail-flyout-title" dir="auto">
            {title}
          </div>
          {links.map((link) => (
            <NavLink
              key={link.to}
              to={link.to}
              className="rail-flyout-item"
              dir="auto"
              onClick={close}
            >
              {link.label}
            </NavLink>
          ))}
        </div>
      )}
    </div>
  )
}

export default RailFlyoutItem
