import { describe, it, expect } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { ConfirmProvider, useConfirm } from './ConfirmDialog'

type Opts = Parameters<ReturnType<typeof useConfirm>>[0]

const Opener = ({ opts }: { opts: Opts }) => {
  const confirm = useConfirm()
  return <button onClick={() => void confirm(opts)}>open</button>
}

const open = (opts: Opts) => {
  const { container } = render(
    <ConfirmProvider>
      <Opener opts={opts} />
    </ConfirmProvider>,
  )
  act(() => screen.getByText('open').click())
  return container.ownerDocument.querySelector('.confirm-overlay')!
}

describe('ConfirmDialog', () => {
  it('carries lang and dir on the overlay when given', () => {
    const overlay = open({ message: 'm', dir: 'rtl', lang: 'he' })
    expect(overlay).toHaveAttribute('dir', 'rtl')
    expect(overlay).toHaveAttribute('lang', 'he')
  })

  it('sets neither attribute by default', () => {
    const overlay = open({ message: 'm' })
    expect(overlay).not.toHaveAttribute('dir')
    expect(overlay).not.toHaveAttribute('lang')
    expect(screen.getByText('Are you sure?')).toBeInTheDocument()
  })
})
