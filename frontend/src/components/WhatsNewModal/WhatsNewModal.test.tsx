import { describe, it, expect, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { switchLanguage } from '@/i18n'
import WhatsNewModal from './WhatsNewModal'

vi.mock('../../services/api', () => ({
  getReleaseNotes: () =>
    Promise.resolve({
      releases: [
        { version: '1.2.3', date: '2026-01-01', title: 'T', highlights: [] },
      ],
    }),
}))

describe('WhatsNewModal', () => {
  it('stays an English left-to-right island while Hebrew is selected', async () => {
    await act(async () => {
      await switchLanguage('he')
    })
    const { container } = render(
      <MemoryRouter>
        <div dir="rtl" lang="he">
          <WhatsNewModal onClose={() => {}} />
        </div>
      </MemoryRouter>,
    )
    const overlay = container.querySelector('.modal-overlay') as HTMLElement
    expect(overlay).toHaveAttribute('dir', 'ltr')
    expect(overlay).toHaveAttribute('lang', 'en')
    expect(overlay.querySelector('.modal-content')).not.toBeNull()
    expect(screen.getByText(/What's New/)).toBeInTheDocument()
    await act(async () => {
      await switchLanguage('en')
    })
  })
})
