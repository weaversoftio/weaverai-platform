import { useState } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import Sidebar from './Sidebar'
import TopBar from './TopBar'
import { UiLinkProvider } from './UiLinkContext'
import OperationsStrip from './OperationsStrip'
import { ServingOpsProvider } from '@/contexts/ServingOpsContext'
import { CatalogDataProvider } from '@/contexts/CatalogDataContext'
import { GlobalSearchProvider } from '@/contexts/GlobalSearchContext'
import { AssistantProvider } from '@/contexts/AssistantContext'
import { useLocaleScope, LTR_ISLAND, isTranslatedRoute } from '@/i18n'
import {
  getSidebarRailCollapsed,
  setSidebarRailCollapsed,
} from '../../utils/sidebarPrefs'
import './Layout.css'

const Layout = ({
  disableFullscreen = false,
  loadingSkeletons = false,
}: {
  disableFullscreen?: boolean
  loadingSkeletons?: boolean
}) => {
  const location = useLocation()
  // The sidebar can shrink to an icon-only rail in both UIs; the choice is remembered.
  const [railCollapsed, setRailCollapsed] = useState(getSidebarRailCollapsed)
  const toggleRail = () => {
    setRailCollapsed((prev) => {
      const next = !prev
      setSidebarRailCollapsed(next)
      return next
    })
  }
  const pathname = (location.pathname || '').replace(/\/$/, '') || '/'
  const scope = useLocaleScope()
  // Pages are English until their stage lists their routes in translatedRoutes.ts.
  const pageScope = isTranslatedRoute(pathname) ? scope : LTR_ISLAND
  const inferenceSegment = pathname.match(/^\/inference\/([^/]+)$/)?.[1]
  const inferencePageSegments = new Set([
    'overview',
    'models',
    'huggingface',
    'upload-model',
    'gpu-operator',
    'monitoring',
    'model-gallery',
  ])
  // Never fullscreen for overview pages.
  const isOverview =
    pathname.endsWith('/databases/overview') ||
    /\/categories\/[^/]+\/overview$/.test(pathname)
  // Fullscreen for embedded app UIs and Headlamp, but not overview/app-detail routes.
  // The "mcp" category is excluded: its detail route renders McpEntryDetail, a
  // plain scrollable page, not an embedded iframe like every other category.
  const isFullscreenRoute =
    !disableFullscreen &&
    !isOverview &&
    (/\/services\/[^/]+$/.test(pathname) ||
      /\/databases\/[^/]+$/.test(pathname) ||
      /\/categories\/(?!mcp\/)[^/]+\/[^/]+$/.test(pathname) ||
      (inferenceSegment != null &&
        !inferencePageSegments.has(inferenceSegment)) ||
      /\/cluster\/headlamp$/i.test(pathname))

  return (
    <UiLinkProvider>
      <CatalogDataProvider>
        <GlobalSearchProvider>
          <AssistantProvider>
            <ServingOpsProvider>
              <div className="layout" lang={scope.lang} dir={scope.dir}>
                <TopBar />
                <OperationsStrip />
                <div className="layout-content">
                  <Sidebar
                    showSkeletons={loadingSkeletons}
                    collapsed={railCollapsed}
                    onToggleCollapse={toggleRail}
                  />
                  <main
                    className={`main-content${isFullscreenRoute ? ' fullscreen-iframe' : ''}`}
                    lang={pageScope.lang}
                    dir={pageScope.dir}
                  >
                    <div key={location.pathname} className="page-transition">
                      <Outlet />
                    </div>
                  </main>
                </div>
              </div>
            </ServingOpsProvider>
          </AssistantProvider>
        </GlobalSearchProvider>
      </CatalogDataProvider>
    </UiLinkProvider>
  )
}

export default Layout
