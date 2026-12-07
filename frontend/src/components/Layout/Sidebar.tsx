import React, { useState, useEffect, useMemo } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  getGatewayComponentStatus,
  getGpuOperatorStatus,
} from '../../services/api'
import { getComponentCategory } from '../../constants/componentCategories'
import { useAuth } from '@/auth/AuthContext'
import { useFeatures } from '@/contexts/FeaturesContext'
import { useServingOps } from '@/contexts/ServingOpsContext'
import { useCatalogData } from '@/contexts/CatalogDataContext'
import type { CatalogSection } from '@/contexts/CatalogDataContext'
import { readSidebarCache, writeSidebarCache } from '@/utils/sidebarCache'
import { appDisplayName } from '@/utils/appDisplayName'
import { SkeletonNavRows } from '@/v2/Skeleton'
import { currentUiVersion } from '@/v2/uiBase'
import { SidebarChevron, SidebarIcon } from './sidebarIcons'
import RailFlyoutItem from './RailFlyoutItem'
import type { RailLink } from './RailFlyoutItem'
import './Sidebar.css'

interface SidebarProps {
  /** v2: show shimmering placeholders while catalog data is still loading. */
  showSkeletons?: boolean
  collapsed?: boolean
  onToggleCollapse?: () => void
}

const Sidebar = ({
  showSkeletons = false,
  collapsed = false,
  onToggleCollapse,
}: SidebarProps) => {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  // Reactive, unlike localStorage['weaverai_role'], which is written by an
  // effect and so lags a render after an OIDC login.
  const { isAdmin } = useAuth()
  const {
    skillsEnabled,
    skillsMarketplaceEnabled,
    appsSectionEnabled,
    globalSearchEnabled,
  } = useFeatures()
  const servingOps = useServingOps()
  const [expandedSections, setExpandedSections] = useState<
    Record<string, boolean>
  >(() => {
    // Restore what the user last expanded/collapsed; unknown sections default open.
    const saved = readSidebarCache<Record<string, unknown>>(
      'expandedSections',
      {},
    )
    const restored: Record<string, boolean> = {}
    if (saved && typeof saved === 'object') {
      for (const [key, value] of Object.entries(saved)) {
        if (typeof value === 'boolean') restored[key] = value
      }
    }
    return { cluster: true, inference: true, skills: true, ...restored }
  })
  const {
    categories: catalogSections,
    componentsWithUI,
    categoriesLoaded,
    componentsLoaded,
  } = useCatalogData()
  const [gpuOperatorInstalled, setGpuOperatorInstalled] = useState(() =>
    readSidebarCache('gpuOperatorInstalled', false),
  )
  const [litellmInstalled, setLitellmInstalled] = useState(() =>
    readSidebarCache('litellmInstalled', false),
  )
  const [appSearchQuery, setAppSearchQuery] = useState('')

  useEffect(() => {
    setExpandedSections((prev) => {
      const next = { ...prev }
      for (const s of catalogSections) {
        if (next[s.key] === undefined) next[s.key] = true
      }
      return next
    })
  }, [catalogSections])

  useEffect(() => {
    loadGpuOperatorState()
    loadGatewayUiState()

    const handleHttpRouteCreated = () => {
      loadGpuOperatorState()
      loadGatewayUiState()
    }

    const handleInstallationComplete = () => {
      loadGpuOperatorState()
      loadGatewayUiState()
    }

    window.addEventListener('httproute-created', handleHttpRouteCreated)
    window.addEventListener('installation-complete', handleInstallationComplete)

    return () => {
      window.removeEventListener('httproute-created', handleHttpRouteCreated)
      window.removeEventListener(
        'installation-complete',
        handleInstallationComplete,
      )
    }
  }, [])

  const loadGatewayUiState = async () => {
    try {
      const status = await getGatewayComponentStatus('litellm')
      const installed = (status?.status || '').toLowerCase() === 'installed'
      setLitellmInstalled(installed)
      writeSidebarCache('litellmInstalled', installed)
    } catch {
      // Keep the cached value on failure.
    }
  }

  const loadGpuOperatorState = async () => {
    try {
      const status = await getGpuOperatorStatus()
      setGpuOperatorInstalled(Boolean(status?.installed))
      writeSidebarCache('gpuOperatorInstalled', Boolean(status?.installed))
    } catch {
      // Keep the cached value on failure.
    }
  }

  const toggleSection = (section: string) => {
    const next = { ...expandedSections, [section]: !expandedSections[section] }
    setExpandedSections(next)
    writeSidebarCache('expandedSections', next)
  }

  const isPathActive = (basePath: string) =>
    location.pathname === basePath ||
    location.pathname.startsWith(`${basePath}/`)

  const headerClass = (isActive: boolean) =>
    isActive ? 'nav-section-header is-active' : 'nav-section-header'

  const getSectionTitleClass = (isActive: boolean) =>
    isActive
      ? 'nav-section-title nav-section-title-link active'
      : 'nav-section-title nav-section-title-link'

  const handleSectionHeaderKeyDown = (
    event: React.KeyboardEvent,
    targetPath: string,
  ) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      navigate(targetPath)
    }
  }

  const uiMonitoringSection = catalogSections.find(
    (section) => section.key === 'ui-monitoring',
  )
  const remainingCategorySections = catalogSections.filter(
    (section) => section.key !== 'ui-monitoring',
  )

  const categoryTitleByKey = useMemo(() => {
    const map: Record<string, string> = {}
    catalogSections.forEach((section) => {
      map[section.key] = section.title
    })
    return map
  }, [catalogSections])

  const appSearchResults = useMemo(() => {
    const q = appSearchQuery.trim().toLowerCase()
    if (!q) return []
    return componentsWithUI
      .map((component) => ({
        component,
        category: getComponentCategory(component),
      }))
      .filter(
        ({ component, category }) =>
          Boolean(category) &&
          (component.app_name || component.name).toLowerCase().includes(q),
      )
      .slice(0, 8)
      .map(({ component, category }) => {
        const key = category as string
        return {
          id: component.name,
          label: component.app_name || component.name,
          categoryTitle: categoryTitleByKey[key] || key,
          path: `/categories/${key}/${component.name.toLowerCase()}`,
        }
      })
  }, [appSearchQuery, componentsWithUI, categoryTitleByKey])

  const goToSearchResult = (result: { path: string }) => {
    navigate(result.path)
    setAppSearchQuery('')
  }

  const handleSearchKeyDown = (
    event: React.KeyboardEvent<HTMLInputElement>,
  ) => {
    if (event.key === 'Escape') {
      setAppSearchQuery('')
    } else if (event.key === 'Enter') {
      const first = appSearchResults[0]
      if (first) {
        event.preventDefault()
        goToSearchResult(first)
      }
    }
  }

  const renderCategorySection = (section: CatalogSection) => {
    const sectionComponents = componentsWithUI.filter(
      (component) => getComponentCategory(component) === section.key,
    )

    return (
      <div className="nav-section" key={section.key}>
        <div
          className={headerClass(isPathActive(`/categories/${section.key}`))}
          role="button"
          tabIndex={0}
          onClick={() => toggleSection(section.key)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              toggleSection(section.key)
            }
          }}
        >
          <span
            className={getSectionTitleClass(
              isPathActive(`/categories/${section.key}`),
            )}
          >
            <SidebarIcon name={section.key} />
            <span dir="auto">{section.title}</span>
          </span>
          <span className="nav-section-icon">
            <button
              type="button"
              className="nav-section-toggle"
              onClick={(event) => {
                event.stopPropagation()
                toggleSection(section.key)
              }}
              aria-label={t(
                expandedSections[section.key]
                  ? 'shell.sidebar.collapseSection'
                  : 'shell.sidebar.expandSection',
                { section: section.title },
              )}
            >
              <SidebarChevron open={expandedSections[section.key]} />
            </button>
          </span>
        </div>
        {expandedSections[section.key] && (
          <div className="nav-section-items">
            <NavLink
              to={`/categories/${section.key}/overview`}
              className="nav-item"
              title={t('shell.sidebar.sectionOverviewTitle', {
                section: section.title,
              })}
            >
              {t('shell.sidebar.overview')}
            </NavLink>
            {sectionComponents.map((component) => {
              const displayName = appDisplayName(
                component.name,
                component.app_name,
              )
              return (
                <NavLink
                  key={component.name}
                  to={`/categories/${section.key}/${component.name.toLowerCase()}`}
                  className="nav-item"
                  title={t('shell.sidebar.accessUi', { name: displayName })}
                >
                  <span dir="auto">{displayName}</span>
                </NavLink>
              )
            })}
            {showSkeletons &&
              !componentsLoaded &&
              sectionComponents.length === 0 && <SkeletonNavRows count={2} />}
          </div>
        )}
      </div>
    )
  }

  const categoryLinks = (section: CatalogSection): RailLink[] => {
    const apps = componentsWithUI
      .filter((component) => getComponentCategory(component) === section.key)
      .map((component) => ({
        to: `/categories/${section.key}/${component.name.toLowerCase()}`,
        label: appDisplayName(component.name, component.app_name),
      }))
    return [
      {
        to: `/categories/${section.key}/overview`,
        label: t('shell.sidebar.overview'),
      },
      ...apps,
    ]
  }

  const categorySectionPath = (section: CatalogSection): string =>
    `/categories/${section.key}/overview`

  const inferenceLinks: RailLink[] = [
    { to: '/inference/overview', label: t('shell.sidebar.overview') },
    { to: '/inference/monitoring', label: t('shell.sidebar.monitoring') },
    { to: '/inference/model-gallery', label: t('shell.sidebar.modelGallery') },
    { to: '/inference/models', label: t('shell.sidebar.models') },
    ...(gpuOperatorInstalled
      ? [
          {
            to: '/inference/huggingface',
            label: t('shell.sidebar.huggingFace'),
          },
          { to: '/inference/gpu-operator', label: t('shell.sidebar.operator') },
        ]
      : []),
    ...(litellmInstalled
      ? [{ to: '/inference/litellm', label: t('shell.sidebar.liteLlm') }]
      : []),
  ]

  const servingSectionPath = '/inference/overview'

  const skillsLinks: RailLink[] = [
    { to: '/skills/installed', label: t('shell.sidebar.installed') },
    ...(skillsMarketplaceEnabled
      ? [{ to: '/skills/marketplace', label: t('shell.sidebar.marketplace') }]
      : []),
    ...(isAdmin
      ? [{ to: '/skills/sources', label: t('shell.sidebar.sources') }]
      : []),
  ]

  const railSections: {
    key: string
    title: string
    path: string
    activeBase: string
    links: RailLink[]
  }[] = [
    {
      key: 'cluster',
      title: t('shell.sidebar.sections.cluster'),
      path: '/cluster/overview',
      activeBase: '/cluster',
      links: [],
    },
    ...(uiMonitoringSection
      ? [
          {
            key: uiMonitoringSection.key,
            title: uiMonitoringSection.title,
            path: categorySectionPath(uiMonitoringSection),
            activeBase: `/categories/${uiMonitoringSection.key}`,
            links: categoryLinks(uiMonitoringSection),
          },
        ]
      : []),
    {
      key: 'inference',
      title: t('shell.sidebar.sections.serving'),
      path: servingSectionPath,
      activeBase: '/inference',
      links: inferenceLinks,
    },
    ...(appsSectionEnabled
      ? [
          {
            key: 'apps',
            title: t('shell.sidebar.sections.apps'),
            path: '/apps/overview',
            activeBase: '/apps',
            links: [],
          },
        ]
      : []),
    ...(skillsEnabled
      ? [
          {
            key: 'skills',
            title: t('shell.sidebar.sections.skills'),
            path: '/skills/installed',
            activeBase: '/skills',
            links: skillsLinks,
          },
        ]
      : []),
    ...remainingCategorySections.map((section) => ({
      key: section.key,
      title: section.title,
      path: categorySectionPath(section),
      activeBase: `/categories/${section.key}`,
      links: categoryLinks(section),
    })),
  ]

  return (
    <aside className={`sidebar${collapsed ? ' sidebar-rail' : ''}`}>
      <div className="sidebar-body">
        {!collapsed &&
          !(currentUiVersion() === 'v2' && globalSearchEnabled) && (
            <div className="sidebar-search">
              <input
                type="search"
                className="sidebar-search-input"
                placeholder={t('shell.sidebar.searchPlaceholder')}
                aria-label={t('shell.sidebar.searchLabel')}
                value={appSearchQuery}
                onChange={(event) => setAppSearchQuery(event.target.value)}
                onKeyDown={handleSearchKeyDown}
              />
              {appSearchQuery.trim() && (
                <div className="sidebar-search-results">
                  {appSearchResults.length === 0 ? (
                    <div className="sidebar-search-empty">
                      {t('shell.sidebar.noApps')}
                    </div>
                  ) : (
                    appSearchResults.map((result) => (
                      <div
                        key={result.id}
                        className="sidebar-search-result"
                        role="button"
                        tabIndex={0}
                        onClick={() => goToSearchResult(result)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            goToSearchResult(result)
                          }
                        }}
                      >
                        <span className="sidebar-search-result-name" dir="auto">
                          {result.label}
                        </span>
                        <span
                          className="sidebar-search-result-category"
                          dir="auto"
                        >
                          {result.categoryTitle}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
        {collapsed ? (
          <nav className="sidebar-nav sidebar-nav-rail">
            {railSections.map((section) => (
              <RailFlyoutItem
                key={section.key}
                sectionKey={section.key}
                title={section.title}
                path={section.path}
                active={isPathActive(section.activeBase)}
                links={section.links}
              />
            ))}
          </nav>
        ) : (
          <nav className="sidebar-nav">
            <div className="nav-section">
              <div
                className={headerClass(isPathActive('/cluster'))}
                role="button"
                tabIndex={0}
                onClick={() => navigate('/cluster/overview')}
                onKeyDown={(event) =>
                  handleSectionHeaderKeyDown(event, '/cluster/overview')
                }
              >
                <span
                  className={getSectionTitleClass(isPathActive('/cluster'))}
                >
                  <SidebarIcon name="cluster" />
                  {t('shell.sidebar.sections.cluster')}
                </span>
              </div>
            </div>

            {uiMonitoringSection && renderCategorySection(uiMonitoringSection)}

            <div className="nav-section">
              <div
                className={headerClass(isPathActive('/inference'))}
                role="button"
                tabIndex={0}
                onClick={() => toggleSection('inference')}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    toggleSection('inference')
                  }
                }}
              >
                <span
                  className={getSectionTitleClass(isPathActive('/inference'))}
                >
                  <SidebarIcon name="inference" />
                  {t('shell.sidebar.sections.serving')}
                </span>
                <span className="nav-section-icon">
                  <button
                    type="button"
                    className="nav-section-toggle"
                    onClick={(event) => {
                      event.stopPropagation()
                      toggleSection('inference')
                    }}
                    aria-label={t(
                      expandedSections.inference
                        ? 'shell.sidebar.collapseSection'
                        : 'shell.sidebar.expandSection',
                      { section: t('shell.sidebar.sections.serving') },
                    )}
                  >
                    <SidebarChevron open={expandedSections.inference} />
                  </button>
                </span>
              </div>
              {expandedSections.inference && (
                <div className="nav-section-items">
                  <NavLink
                    to="/inference/overview"
                    className="nav-item"
                    title={t('shell.sidebar.sectionOverviewTitle', {
                      section: t('shell.sidebar.sections.serving'),
                    })}
                  >
                    {t('shell.sidebar.overview')}
                  </NavLink>
                  <NavLink
                    to="/inference/monitoring"
                    className="nav-item"
                    title={t('shell.sidebar.modelMonitoringTitle')}
                  >
                    {t('shell.sidebar.monitoring')}
                  </NavLink>
                  <NavLink to="/inference/model-gallery" className="nav-item">
                    {t('shell.sidebar.modelGallery')}
                  </NavLink>
                  <NavLink to="/inference/models" className="nav-item">
                    {t('shell.sidebar.models')}
                    {servingOps &&
                      (servingOps.failedCount > 0 ||
                        servingOps.runningCount > 0) && (
                        <span
                          className={`nav-item-count${servingOps.failedCount > 0 ? ' is-alert' : ''}`}
                        >
                          {servingOps.failedCount > 0
                            ? servingOps.failedCount
                            : servingOps.runningCount}
                        </span>
                      )}
                  </NavLink>
                  {gpuOperatorInstalled && (
                    <NavLink to="/inference/huggingface" className="nav-item">
                      {t('shell.sidebar.huggingFace')}
                    </NavLink>
                  )}
                  {gpuOperatorInstalled && (
                    <NavLink to="/inference/gpu-operator" className="nav-item">
                      {t('shell.sidebar.operator')}
                    </NavLink>
                  )}
                  {litellmInstalled ? (
                    <NavLink
                      to="/inference/litellm"
                      className="nav-item"
                      title={t('shell.sidebar.accessUi', {
                        name: t('shell.sidebar.liteLlm'),
                      })}
                    >
                      {t('shell.sidebar.liteLlm')}
                    </NavLink>
                  ) : null}
                </div>
              )}
            </div>

            {appsSectionEnabled && (
              <div className="nav-section">
                <div
                  className={headerClass(isPathActive('/apps'))}
                  role="button"
                  tabIndex={0}
                  onClick={() => navigate('/apps/overview')}
                  onKeyDown={(event) =>
                    handleSectionHeaderKeyDown(event, '/apps/overview')
                  }
                >
                  <span className={getSectionTitleClass(isPathActive('/apps'))}>
                    <SidebarIcon name="apps" />
                    {t('shell.sidebar.sections.apps')}
                  </span>
                </div>
              </div>
            )}

            {skillsEnabled && (
              <div className="nav-section">
                <div
                  className={headerClass(isPathActive('/skills'))}
                  role="button"
                  tabIndex={0}
                  onClick={() => toggleSection('skills')}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault()
                      toggleSection('skills')
                    }
                  }}
                >
                  <span
                    className={getSectionTitleClass(isPathActive('/skills'))}
                  >
                    <SidebarIcon name="skills" />
                    {t('shell.sidebar.sections.skills')}
                  </span>
                  <span className="nav-section-icon">
                    <button
                      type="button"
                      className="nav-section-toggle"
                      onClick={(event) => {
                        event.stopPropagation()
                        toggleSection('skills')
                      }}
                      aria-label={t(
                        expandedSections.skills
                          ? 'shell.sidebar.collapseSection'
                          : 'shell.sidebar.expandSection',
                        { section: t('shell.sidebar.sections.skills') },
                      )}
                    >
                      <SidebarChevron open={expandedSections.skills} />
                    </button>
                  </span>
                </div>
                {expandedSections.skills && (
                  <div className="nav-section-items">
                    <NavLink to="/skills/installed" className="nav-item">
                      {t('shell.sidebar.installed')}
                    </NavLink>
                    {skillsMarketplaceEnabled && (
                      <NavLink to="/skills/marketplace" className="nav-item">
                        {t('shell.sidebar.marketplace')}
                      </NavLink>
                    )}
                    {isAdmin && (
                      <NavLink to="/skills/sources" className="nav-item">
                        {t('shell.sidebar.sources')}
                      </NavLink>
                    )}
                  </div>
                )}
              </div>
            )}

            {remainingCategorySections.map((section) =>
              renderCategorySection(section),
            )}
            {showSkeletons && !categoriesLoaded && (
              <SkeletonNavRows count={4} />
            )}
          </nav>
        )}
      </div>
      {onToggleCollapse && (
        <div className="sidebar-footer">
          <button
            type="button"
            className="sidebar-collapse-toggle"
            onClick={onToggleCollapse}
            aria-label={t(
              collapsed
                ? 'shell.sidebar.expandSidebar'
                : 'shell.sidebar.collapseSidebar',
            )}
            title={t(
              collapsed
                ? 'shell.sidebar.expandSidebar'
                : 'shell.sidebar.collapseSidebar',
            )}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              className={`sidebar-collapse-icon${collapsed ? ' is-collapsed' : ''}`}
              aria-hidden="true"
            >
              <path
                d="M15 6L9 12L15 18"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            {!collapsed && <span>{t('shell.sidebar.collapse')}</span>}
          </button>
        </div>
      )}
    </aside>
  )
}

export default Sidebar
