import type { CatalogComponent } from '@/types/domain'

/** Installed apps only (same rule the sidebar uses). */
export const filterInstalled = (all: CatalogComponent[]): CatalogComponent[] =>
  (all || []).filter(
    (c) =>
      (c.status || '').toLowerCase() === 'installed' ||
      (c.installation_state || '').toLowerCase() === 'completed',
  )
