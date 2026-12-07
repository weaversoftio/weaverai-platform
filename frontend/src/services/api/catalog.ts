import { api } from './client'
import { CATALOG_BASE } from './catalogFactory'
import type { Catalog } from '@/types/domain'

export const getCatalogCategories = async () => {
  const { data } = await api.get('/api/catalog/categories')
  return data
}

export const getCatalogHttpRoutes = async (catalog: Catalog, name: string) => {
  const base = CATALOG_BASE[catalog]
  if (!base) {
    throw new Error(`Unknown catalog for catalog-httproutes: ${catalog}`)
  }
  const { data } = await api.get(`${base}/${name}/catalog-httproutes`)
  return data
}
