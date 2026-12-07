import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { switchLanguage } from '@/i18n'
import OperationsStrip from './OperationsStrip'

const ops = vi.hoisted(() => ({
  visible: [] as unknown[],
}))
vi.mock('@/contexts/ServingOpsContext', () => ({
  useServingOps: () => ({ visible: ops.visible, hide: vi.fn() }),
}))

const renderStrip = (error: string) => {
  ops.visible = [
    {
      id: 1,
      status: 'failed',
      gallery_model_name: 'llama',
      error,
    },
  ]
  return render(
    <MemoryRouter>
      <OperationsStrip />
    </MemoryRouter>,
  )
}

describe('OperationsStrip failed import', () => {
  afterEach(async () => {
    await act(async () => {
      await switchLanguage('en')
    })
  })

  it('keeps the English sentence and isolates the backend error', () => {
    const { container } = renderStrip('disk full')
    expect(
      container.querySelector('.serving-ops-strip-main'),
    ).toHaveTextContent('Failed import llama — disk full')
    expect(container.querySelectorAll('bdi')).toHaveLength(2)
  })

  it('renders backend markup as text in Hebrew', async () => {
    await act(async () => {
      await switchLanguage('he')
    })
    const { container } = renderStrip('<b>bad</b> disk')
    expect(
      container.querySelector('.serving-ops-strip-main'),
    ).toHaveTextContent('ייבוא המודל llama נכשל — <b>bad</b> disk')
    expect(container.querySelector('b')).toBeNull()
  })
})
