import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react'
import { getCatalogCategories, getComponentsWithUI } from '@/services/api'
import type { CatalogComponent } from '@/types/domain'
import { readSidebarCache, writeSidebarCache } from '@/utils/sidebarCache'

export interface CatalogSection {
  key: string
  title: string
  [key: string]: unknown
}

export interface CatalogData {
  categories: CatalogSection[]
  componentsWithUI: CatalogComponent[]
  categoriesLoaded: boolean
  componentsLoaded: boolean
}

const EMPTY: CatalogData = {
  categories: [],
  componentsWithUI: [],
  categoriesLoaded: false,
  componentsLoaded: false,
}

export const CatalogDataContext = createContext<CatalogData>(EMPTY)

/** Catalog data the sidebar already loads; read it instead of re-fetching. */
export const useCatalogData = (): CatalogData => useContext(CatalogDataContext)

const isInstalled = (c: CatalogComponent): boolean =>
  (c.status || '').toLowerCase() === 'installed' ||
  (c.installation_state || '').toLowerCase() === 'completed'

export function CatalogDataProvider({ children }: { children: ReactNode }) {
  const [categories, setCategories] = useState<CatalogSection[]>(() =>
    readSidebarCache<CatalogSection[]>('categories', []),
  )
  const [componentsWithUI, setComponentsWithUI] = useState<CatalogComponent[]>(
    () => readSidebarCache<CatalogComponent[]>('componentsWithUI', []),
  )
  const [categoriesLoaded, setCategoriesLoaded] = useState(
    () => categories.length > 0,
  )
  const [componentsLoaded, setComponentsLoaded] = useState(
    () => componentsWithUI.length > 0,
  )

  useEffect(() => {
    const load = async () => {
      try {
        const data = (await getCatalogCategories()) || []
        setCategories(data)
        writeSidebarCache('categories', data)
      } catch (err) {
        // Keep the cached sections on failure.
        console.error('Failed to load catalog categories:', err)
      } finally {
        setCategoriesLoaded(true)
      }
    }
    load()
  }, [])

  useEffect(() => {
    const load = async () => {
      try {
        const all = (await getComponentsWithUI()) || []
        const installed = all.filter(isInstalled)
        setComponentsWithUI(installed)
        writeSidebarCache('componentsWithUI', installed)
      } catch (err) {
        // Keep the cached list on failure.
        console.error('Failed to load components with UI:', err)
      } finally {
        setComponentsLoaded(true)
      }
    }
    load()
    window.addEventListener('httproute-created', load)
    window.addEventListener('installation-complete', load)
    return () => {
      window.removeEventListener('httproute-created', load)
      window.removeEventListener('installation-complete', load)
    }
  }, [])

  return (
    <CatalogDataContext.Provider
      value={{
        categories,
        componentsWithUI,
        categoriesLoaded,
        componentsLoaded,
      }}
    >
      {children}
    </CatalogDataContext.Provider>
  )
}
