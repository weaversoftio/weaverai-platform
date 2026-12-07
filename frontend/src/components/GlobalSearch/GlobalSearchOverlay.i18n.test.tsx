import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import GlobalSearchOverlay from './GlobalSearchOverlay'
import { switchLanguage } from '@/i18n'

const items = vi.hoisted(() => [
  {
    id: 'c',
    type: 'Cluster',
    label: 'alpha',
    sublabel: '',
    path: '/c',
    keywords: '',
  },
  {
    id: 'd',
    type: 'Database',
    label: 'beta',
    sublabel: '',
    path: '/d',
    keywords: '',
  },
  {
    id: 's',
    type: 'Service',
    label: 'gamma',
    sublabel: '',
    path: '/s',
    keywords: '',
  },
  {
    id: 'm',
    type: 'Model deployment',
    label: 'delta',
    sublabel: '',
    path: '/m',
    keywords: '',
  },
  {
    id: 'k',
    type: 'Skill',
    label: 'epsilon',
    sublabel: '',
    path: '/k',
    keywords: '',
  },
  ...['Serving', 'Category', 'Component', 'Widget'].map((type, i) => ({
    id: `x${i}`,
    type,
    label: `item${i}`,
    sublabel: '',
    path: `/x${i}`,
    keywords: '',
  })),
])
vi.mock('@/hooks/useGlobalSearchIndex', () => ({
  useGlobalSearchIndex: () => ({ getIndex: () => Promise.resolve(items) }),
}))

const renderOverlay = () =>
  render(<GlobalSearchOverlay onClose={vi.fn()} onNavigate={vi.fn()} />)

describe('GlobalSearchOverlay i18n', () => {
  it('is ltr English by default with English type badges', async () => {
    const { container } = renderOverlay()
    expect(
      screen.getByPlaceholderText(
        'Search clusters, services, databases, models...',
      ),
    ).toBeInTheDocument()
    expect(container.firstElementChild).toHaveAttribute('dir', 'ltr')
    expect(container.firstElementChild).toHaveAttribute('lang', 'en')
    expect(await screen.findByText('Model deployment')).toBeInTheDocument()
    expect(screen.getByText('Cluster')).toBeInTheDocument()
  })

  it('is rtl Hebrew with translated badges; unknown types fall back', async () => {
    await switchLanguage('he')
    const { container } = renderOverlay()
    expect(
      screen.getByPlaceholderText(
        'חיפוש בקלאסטרים, שירותים, מסדי נתונים, מודלים...',
      ),
    ).toBeInTheDocument()
    expect(container.firstElementChild).toHaveAttribute('dir', 'rtl')
    expect(container.firstElementChild).toHaveAttribute('lang', 'he')
    for (const label of ['קלאסטר', 'מסד נתונים', 'שירות', 'פריסת מודל'])
      expect(await screen.findByText(label)).toBeInTheDocument()
    for (const label of ['כישור', 'הגשה', 'קטגוריה', 'רכיב'])
      expect(screen.getByText(label)).toBeInTheDocument()
    expect(screen.getByText('Widget')).toBeInTheDocument()
  })

  it('translates the empty state', async () => {
    await switchLanguage('he')
    renderOverlay()
    await screen.findByText('קלאסטר')
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'zzzz' },
    })
    expect(screen.getByText('לא נמצאו תוצאות')).toBeInTheDocument()
  })
})
