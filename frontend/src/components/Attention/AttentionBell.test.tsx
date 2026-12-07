import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { switchLanguage } from '@/i18n'
import AttentionBell from './AttentionBell'
import type { AttentionItem } from './attentionItems'

const hook = vi.hoisted(() => ({
  items: [] as AttentionItem[],
  assistant: { enabled: false, ask: vi.fn() },
}))
vi.mock('@/contexts/AssistantContext', () => ({
  useAssistant: () => ({
    enabled: hook.assistant.enabled,
    askAssistant: hook.assistant.ask,
  }),
}))
vi.mock('./useAttention', () => ({
  useAttention: () => ({ items: hook.items }),
}))

const item = (over: Partial<AttentionItem>): AttentionItem => ({
  id: 'app:x',
  severity: 'red',
  title: 'X',
  detail: '1/2 pods ready · 1 failing',
  to: '/categories/custom/x',
  source: 'app',
  ...over,
})
const renderBell = () =>
  render(
    <MemoryRouter>
      <AttentionBell />
    </MemoryRouter>,
  )

describe('AttentionBell', () => {
  beforeEach(() => {
    hook.items = []
    hook.assistant.enabled = false
    hook.assistant.ask.mockReset()
  })

  it('is quiet when nothing needs attention', () => {
    renderBell()
    const btn = screen.getByRole('button', { name: /nothing needs attention/i })
    expect(btn.querySelector('.attention-badge')).toBeNull()
    fireEvent.click(btn)
    expect(screen.getByText(/all good/i)).toBeInTheDocument()
  })

  it('renders the panel inside the bell wrapper so it anchors to the bell', () => {
    renderBell()
    fireEvent.click(
      screen.getByRole('button', { name: /nothing needs attention/i }),
    )
    const panel = screen.getByRole('dialog')
    expect(panel.parentElement).toHaveClass('attention')
    expect(panel).toHaveClass('attention-panel')
  })

  it('shows a red count badge when something is failing', () => {
    hook.items = [
      item({}),
      item({ id: 'app:y', title: 'Y', severity: 'yellow' }),
    ]
    renderBell()
    const btn = screen.getByRole('button', { name: /2 items need attention/i })
    const badge = btn.querySelector('.attention-badge')!
    expect(badge.textContent).toBe('2')
    expect(badge.className).toContain('attention-badge-red')
  })

  it('shows an amber badge when there are only warnings', () => {
    hook.items = [item({ severity: 'yellow' })]
    renderBell()
    expect(
      screen
        .getByRole('button', { name: /1 item needs attention/i })
        .querySelector('.attention-badge')!.className,
    ).toContain('attention-badge-yellow')
  })

  it('lists the items with a link to each and an Overview link', () => {
    hook.items = [
      item({ title: 'acmeops' }),
      item({
        id: 'serving:deploy:1',
        title: 'llama',
        detail: 'Deployment failed',
        to: '/inference/monitoring',
        source: 'serving',
      }),
    ]
    renderBell()
    fireEvent.click(
      screen.getByRole('button', { name: /2 items need attention/i }),
    )
    const panel = screen.getByRole('dialog', { name: /needs attention/i })
    expect(panel).toHaveTextContent('acmeops')
    expect(panel).toHaveTextContent('1/2 pods ready · 1 failing')
    const links = screen.getAllByRole('link', { name: /^view /i })
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/categories/custom/x',
      '/inference/monitoring',
    ])
    expect(screen.getByRole('link', { name: /overview/i })).toHaveAttribute(
      'href',
      '/cluster/overview',
    )
  })

  it('closes on Escape, on an outside click, and after following a link', () => {
    hook.items = [item({})]
    renderBell()
    const open = () =>
      fireEvent.click(
        screen.getByRole('button', { name: /1 item needs attention/i }),
      )
    open()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    open()
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('dialog')).toBeNull()
    open()
    fireEvent.click(screen.getByRole('link', { name: /^view /i }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('offers Ask per item when the assistant is on, and sends a question about that item', () => {
    hook.assistant.enabled = true
    hook.items = [
      item({
        title: 'acmeops',
        detail: '2/3 pods ready · 1 failing · ImagePullBackOff',
      }),
      item({
        id: 'serving:deploy:1',
        title: 'llama',
        detail: 'Deployment failed',
        to: '/inference/monitoring',
        source: 'serving',
      }),
    ]
    renderBell()
    fireEvent.click(
      screen.getByRole('button', { name: /2 items need attention/i }),
    )
    fireEvent.click(
      screen.getByRole('button', { name: /ask the assistant about llama/i }),
    )
    expect(hook.assistant.ask).toHaveBeenCalledTimes(1)
    const q = hook.assistant.ask.mock.calls[0][0] as string
    expect(q).toContain('"llama"')
    expect(q).toContain('Deployment failed')
    expect(screen.queryByRole('dialog')).toBeNull() // panel closes
  })

  it('has no Ask buttons when the assistant is off', () => {
    hook.items = [item({})]
    renderBell()
    fireEvent.click(
      screen.getByRole('button', { name: /1 item needs attention/i }),
    )
    expect(
      screen.queryByRole('button', { name: /ask the assistant/i }),
    ).toBeNull()
  })

  describe('in Hebrew', () => {
    afterEach(async () => {
      await act(async () => {
        await switchLanguage('en')
      })
    })

    it('translates the button, the panel and the plural forms', async () => {
      await act(async () => {
        await switchLanguage('he')
      })
      const label = (n: number) => {
        hook.items = Array.from({ length: n }, (_, i) =>
          item({ id: `app:${i}`, title: `T${i}` }),
        )
        const { unmount } = renderBell()
        const name = screen
          .getByRole('button', { name: /תשומת לב/ })
          .getAttribute('aria-label')
        unmount()
        return name
      }
      expect(label(1)).toBe('פריט אחד דורש תשומת לב')
      expect(label(2)).toBe('שני פריטים דורשים תשומת לב')
      expect(label(5)).toBe('5 פריטים דורשים תשומת לב')

      hook.items = []
      renderBell()
      fireEvent.click(
        screen.getByRole('button', { name: 'שום דבר לא דורש תשומת לב' }),
      )
      expect(
        screen.getByRole('dialog', { name: 'דורש תשומת לב' }),
      ).toBeInTheDocument()
      expect(screen.getByText('פתיחת הסקירה')).toBeInTheDocument()
    })
  })
})
