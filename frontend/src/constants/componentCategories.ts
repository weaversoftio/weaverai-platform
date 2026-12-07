import type { CatalogComponent } from '@/types/domain'

/** Category comes from the catalog folder layout via the API (`component.category`). */
export const getComponentCategory = (
  component: Pick<CatalogComponent, 'category'> | null | undefined,
): string | null => {
  const c = (component?.category || '').toLowerCase()
  return c || null
}

export const isDatabaseCategory = (categoryKey: string | null): boolean =>
  categoryKey === 'database'
