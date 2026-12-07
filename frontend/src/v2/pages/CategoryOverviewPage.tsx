import { useCallback, useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { getCatalogCategories, getComponents } from '@/services/api'
import { getComponentCategory } from '@/constants/componentCategories'
import { useFeatures } from '@/contexts/FeaturesContext'
import { getErrorMessage } from '@/utils/errors'
import { readSidebarCache, writeSidebarCache } from '@/utils/sidebarCache'
import McpCatalogList from '@/pages/Categories/Mcp/McpCatalogList'
import type { CatalogComponent } from '@/types/domain'
import AppCard from '../AppCard'
import { LEVEL_ORDER } from '../appUi'
import { filterInstalled } from '../installedApps'
import { IconRefresh } from '../icons'
import { Skeleton } from '../Skeleton'
import { useAppHealth } from '../useAppHealth'
import '@/pages/Cluster/Page.css'

interface CatalogSection {
  key: string
  title: string
  description?: string | null
}

/** v2 category overview: app cards with live health instead of plain links. */
export default function CategoryOverviewPage() {
  const { category = '' } = useParams()
  const { vaultwardenUrl } = useFeatures()

  const [sections, setSections] = useState<CatalogSection[]>(() =>
    readSidebarCache<CatalogSection[]>('categories', []),
  )
  const [sectionsLoaded, setSectionsLoaded] = useState(
    () => sections.length > 0,
  )
  const [components, setComponents] = useState<CatalogComponent[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  const section = useMemo(
    () => sections.find((s) => s.key === category),
    [sections, category],
  )

  const loadSections = useCallback(async () => {
    try {
      const data = (await getCatalogCategories()) || []
      setSections(data)
      writeSidebarCache('categories', data)
    } catch {
      /* keep the cached sections */
    } finally {
      setSectionsLoaded(true)
    }
  }, [])

  const loadComponents = useCallback(async () => {
    try {
      const data: CatalogComponent[] = (await getComponents({ category })) || []
      setComponents(data.filter((c) => getComponentCategory(c) === category))
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to load components'))
      setComponents((prev) => prev ?? [])
    }
  }, [category])

  useEffect(() => {
    void loadSections()
  }, [loadSections])

  useEffect(() => {
    setComponents(null)
    void loadComponents()
  }, [loadComponents])

  const installed = useMemo(
    () => filterInstalled(components ?? []),
    [components],
  )
  const installedNames = useMemo(
    () => new Set(installed.map((c) => c.name)),
    [installed],
  )
  const names = useMemo(() => installed.map((c) => c.name).sort(), [installed])
  const { health, refresh: refreshHealth } = useAppHealth(names)

  const sorted = useMemo(
    () =>
      [...(components ?? [])].sort((a, b) => {
        const rank = (c: CatalogComponent) =>
          !installedNames.has(c.name)
            ? 4
            : LEVEL_ORDER[health?.[c.name]?.level ?? 'green']
        return (
          rank(a) - rank(b) ||
          (a.app_name || a.name).localeCompare(b.app_name || b.name)
        )
      }),
    [components, installedNames, health],
  )

  const refresh = async () => {
    setRefreshing(true)
    try {
      await Promise.all([loadComponents(), refreshHealth()])
    } finally {
      setRefreshing(false)
    }
  }

  if (category === 'mcp') return <McpCatalogList />

  if (!sectionsLoaded) {
    return (
      <div className="page-container v2-ov" role="status" aria-label="Loading">
        <div className="page-header">
          <Skeleton w={260} h={32} spinner />
        </div>
      </div>
    )
  }
  if (!section) {
    return (
      <div className="page-container v2-ov">
        <div className="error-message">Unknown category.</div>
      </div>
    )
  }

  const healthy = installed.filter(
    (c) => health?.[c.name]?.level === 'green',
  ).length
  const notInstalled = (components?.length ?? 0) - installed.length
  const summary = !health
    ? 'Loading status…'
    : [
        `${healthy}/${installed.length} healthy`,
        notInstalled > 0 ? `${notInstalled} not installed` : null,
      ]
        .filter(Boolean)
        .join(' · ')

  return (
    <div className="page-container v2-ov">
      <div className="page-header v2-ov-header">
        <div>
          <h1>{section.title} Overview</h1>
          <p className="page-description">
            {section.description || 'Manage components for this category.'}
          </p>
          {components && components.length > 0 && (
            <p className="v2-ov-summary">{summary}</p>
          )}
        </div>
        <button
          type="button"
          className="v2-btn"
          onClick={refresh}
          disabled={refreshing}
        >
          <IconRefresh />
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      {error && <div className="error-message">{error}</div>}

      {components === null ? (
        <div className="v2-ov-apps" role="status" aria-label="Loading apps">
          {[0, 1, 2, 3].map((i) => (
            <div className="v2-ov-app v2-ov-app-skel" key={i}>
              <Skeleton w={36} h={36} radius={8} spinner={i === 0} />
              <Skeleton w="60%" h={14} />
              <Skeleton w="85%" h={10} />
            </div>
          ))}
        </div>
      ) : components.length === 0 ? (
        <div className="empty-state">
          <p>No components found.</p>
        </div>
      ) : (
        <div className="v2-ov-apps">
          {sorted.map((app) => (
            <AppCard
              key={app.name}
              app={app}
              health={health?.[app.name]}
              vaultwardenUrl={vaultwardenUrl}
              installed={installedNames.has(app.name)}
              showDescription
              fallbackCategory={section.key}
            />
          ))}
        </div>
      )}
    </div>
  )
}
