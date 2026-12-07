import { act, render, screen } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { switchLanguage } from '@/i18n'
import AssistantBubble from './AssistantBubble'

let open = false
vi.mock('@/contexts/AssistantContext', () => ({
  useAssistant: () => ({ isOpen: open, toggle: vi.fn() }),
}))
vi.mock('./AssistantPanel', () => ({
  default: ({ side }: { side?: string }) => (
    <div data-testid="panel" data-side={side} />
  ),
}))

describe('AssistantBubble placement', () => {
  it('sits on the right in English, with its panel', () => {
    open = true
    render(<AssistantBubble />)
    expect(screen.getByRole('button')).toHaveAttribute('data-side', 'right')
    expect(screen.getByTestId('panel')).toHaveAttribute('data-side', 'right')
  })

  it('moves to the left in Hebrew, with its panel, and stays English', async () => {
    open = true
    render(<AssistantBubble />)
    await act(async () => {
      await switchLanguage('he')
    })
    expect(screen.getByRole('button')).toHaveAttribute('data-side', 'left')
    expect(screen.getByTestId('panel')).toHaveAttribute('data-side', 'left')
    expect(screen.getByRole('button')).toHaveAccessibleName(
      'Close Platform Assistant',
    )
  })
})
