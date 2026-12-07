import { getComponentCategory } from '@/constants/componentCategories'
import type { AppHealth } from '@/services/api'
import type { CatalogComponent } from '@/types/domain'

export type Level = AppHealth['level']

export const LEVEL_LABEL: Record<Level, string> = {
  green: 'Ready',
  yellow: 'Starting',
  red: 'Failing',
  unknown: 'Unknown',
}

/** Problems first. */
export const LEVEL_ORDER: Record<Level, number> = {
  red: 0,
  yellow: 1,
  unknown: 2,
  green: 3,
}

export const logoUrl = (app: CatalogComponent): string | null => {
  const logo = app.logo as string | undefined
  if (!logo) return null
  if (/^https?:\/\//.test(logo)) return logo
  return `/api/components/${encodeURIComponent(app.name)}/logo`
}

/** The app's v2 detail page. */
export const appPath = (app: CatalogComponent, fallbackCategory?: string) =>
  `/categories/${getComponentCategory(app) ?? fallbackCategory ?? 'apps'}/${app.name.toLowerCase()}`
