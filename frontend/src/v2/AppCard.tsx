import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ensureComponentHttpRoute, type AppHealth } from '@/services/api'
import type { CatalogComponent } from '@/types/domain'
import { appDescription, appDisplayName } from '@/utils/appDisplayName'
import { Skeleton } from './Skeleton'
import { IconAppWindow, IconKey, IconSettings } from './icons'
import { LEVEL_LABEL, appPath, logoUrl, type Level } from './appUi'

export function StatusPill({ level, label }: { level: Level; label?: string }) {
  return (
    <span className={`v2-status v2-status-${level}`}>
      <span className="v2-status-dot" />
      {label ?? LEVEL_LABEL[level]}
    </span>
  )
}

interface Props {
  app: CatalogComponent
  health: AppHealth | undefined
  vaultwardenUrl: string
  /** Not installed: grey pill, links to Manage (where it can be installed). */
  installed?: boolean
  showDescription?: boolean
  fallbackCategory?: string
  /** Overview style: no logo tile. */
  compact?: boolean
}

const withPageProtocol = (rawUrl: string): string => {
  try {
    const parsed = new URL(rawUrl)
    parsed.protocol = window.location.protocol || parsed.protocol
    return parsed.toString()
  } catch {
    return rawUrl
  }
}

/** One app tile: logo, name, health, and quick actions. */
export default function AppCard({
  app,
  health,
  vaultwardenUrl,
  installed = true,
  showDescription = false,
  fallbackCategory,
  compact = false,
}: Props) {
  const [opening, setOpening] = useState(false)
  const title = appDisplayName(app.name, app.app_name)
  const description = appDescription(app.description)
  const logo = logoUrl(app)
  const detail = appPath(app, fallbackCategory)
  const credentials =
    (app.credentials_url as string | null | undefined) ||
    (vaultwardenUrl
      ? `${vaultwardenUrl}/#/vault?search=${encodeURIComponent(title)}`
      : null)

  const openApp = async () => {
    setOpening(true)
    // Open the tab synchronously (popup blockers), point it at the URL after.
    const tab = window.open('', '_blank')
    if (tab) tab.opener = null
    try {
      const route = await ensureComponentHttpRoute(app.name)
      if (!route.url) throw new Error('No UI URL available.')
      const url = withPageProtocol(route.url)
      if (tab) tab.location.href = url
      else window.open(url, '_blank', 'noopener,noreferrer')
    } catch {
      tab?.close()
    } finally {
      setOpening(false)
    }
  }

  return (
    <article
      className={`v2-ov-app${installed ? '' : ' v2-ov-app-off'}${compact ? ' v2-ov-app-compact' : ''}`}
    >
      <Link
        to={installed ? detail : `${detail}/app`}
        className="v2-ov-app-main"
        aria-label={`Open ${title} details`}
      >
        <div className="v2-ov-app-head">
          {!compact &&
            (logo ? (
              <img
                className="v2-ov-app-logo"
                src={logo}
                alt=""
                onError={(e) => {
                  e.currentTarget.style.display = 'none'
                }}
              />
            ) : (
              <span
                className="v2-ov-app-logo v2-ov-app-logo-fallback"
                aria-hidden="true"
              >
                {title.slice(0, 1).toUpperCase()}
              </span>
            ))}
          <h3 title={title}>{title}</h3>
        </div>
        {showDescription && (
          <p className="v2-ov-app-desc">
            {description || 'No description available.'}
          </p>
        )}
        <div className="v2-ov-app-foot">
          {!installed ? (
            <StatusPill level="unknown" label="Not installed" />
          ) : health ? (
            <>
              <StatusPill level={health.level} />
              <span className="v2-ov-app-pods">
                {health.total > 0
                  ? `${health.ready}/${health.total} pods`
                  : 'no pods'}
              </span>
            </>
          ) : (
            <>
              <Skeleton w={78} h={24} radius={999} />
              <Skeleton w={56} h={10} />
            </>
          )}
        </div>
      </Link>
      <div className="v2-ov-app-actions">
        {installed && app.has_ui && (
          <button
            type="button"
            className="v2-btn v2-btn-sm v2-btn-icon"
            onClick={openApp}
            disabled={opening}
            aria-label={`Open ${title}`}
            title="Open app"
          >
            <IconAppWindow size={14} />
          </button>
        )}
        <Link
          to={`${detail}/app`}
          className="v2-btn v2-btn-sm v2-btn-icon"
          aria-label={`Manage ${title}`}
          title={installed ? 'Manage' : 'Install'}
        >
          <IconSettings size={14} />
        </Link>
        {installed && credentials && (
          <a
            href={credentials}
            target="_blank"
            rel="noopener noreferrer"
            className="v2-btn v2-btn-sm v2-btn-icon"
            aria-label={`Credentials for ${title}`}
            title="Credentials"
          >
            <IconKey size={14} />
          </a>
        )}
      </div>
    </article>
  )
}
