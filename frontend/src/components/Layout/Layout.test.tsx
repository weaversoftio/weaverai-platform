import type { ReactNode } from 'react'
import { describe, it, expect, vi } from 'vitest'
import { render, act } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import Layout from './Layout'
import { switchLanguage } from '@/i18n'

vi.mock('@/contexts/FeaturesContext', () => ({
  useFeatures: () => ({
    sidebarCollapseEnabled: false,
    globalSearchEnabled: false,
  }),
}))
vi.mock('./TopBar', () => ({ default: () => <header data-testid="topbar" /> }))
vi.mock('./Sidebar', () => ({ default: () => <aside data-testid="sidebar" /> }))
vi.mock('./OperationsStrip', () => ({ default: () => null }))
vi.mock('./UiLinkContext', () => ({
  UiLinkProvider: ({ children }: { children: ReactNode }) => children,
}))
vi.mock('@/contexts/CatalogDataContext', () => ({
  CatalogDataProvider: ({ children }: { children: ReactNode }) => children,
}))
vi.mock('@/contexts/GlobalSearchContext', () => ({
  GlobalSearchProvider: ({ children }: { children: ReactNode }) => children,
}))
vi.mock('@/contexts/AssistantContext', () => ({
  AssistantProvider: ({ children }: { children: ReactNode }) => children,
}))
vi.mock('@/contexts/ServingOpsContext', () => ({
  ServingOpsProvider: ({ children }: { children: ReactNode }) => children,
}))
vi.mock('../../v2/uiBase', () => ({
  currentUiVersion: () => 'v1',
}))

const renderLayout = (path = '/cluster/overview') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route path="cluster/overview" element={<div>page</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

describe('Layout locale scope', () => {
  it('mirrors the shell in Hebrew but keeps the page area English and left-to-right', async () => {
    renderLayout('/cluster/overview')
    await act(async () => {
      await switchLanguage('he')
    })
    const layout = document.querySelector('.layout') as HTMLElement
    expect(layout).toHaveAttribute('dir', 'rtl')
    expect(layout).toHaveAttribute('lang', 'he')
    const main = document.querySelector('main.main-content') as HTMLElement
    expect(main).toHaveAttribute('dir', 'ltr')
    expect(main).toHaveAttribute('lang', 'en')
    expect(document.documentElement.dir).not.toBe('rtl')
  })

  it('lets a translated route follow the chosen direction', async () => {
    const { TRANSLATED_ROUTE_PREFIXES } = await import('@/i18n')
    ;(TRANSLATED_ROUTE_PREFIXES as string[]).push('/cluster')
    try {
      renderLayout('/cluster/overview')
      await act(async () => {
        await switchLanguage('he')
      })
      const main = document.querySelector('main.main-content') as HTMLElement
      expect(main).toHaveAttribute('dir', 'rtl')
    } finally {
      ;(TRANSLATED_ROUTE_PREFIXES as string[]).pop()
    }
  })
})
