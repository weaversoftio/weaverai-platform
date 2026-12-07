import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import FeedbackDialog from './FeedbackDialog'
import * as api from '../../services/api'
import { switchLanguage } from '@/i18n'

vi.mock('../../services/api', () => ({ submitFeedback: vi.fn() }))
const feat = vi.hoisted(() => ({ version: '1.2.3' }))
vi.mock('../../contexts/FeaturesContext', () => ({
  useFeatures: () => ({ platformVersion: feat.version }),
}))
const ui = vi.hoisted(() => ({ version: 'v1' as 'v1' | 'v2' }))
vi.mock('../../v2/uiBase', () => ({ currentUiVersion: () => ui.version }))
const mocked = vi.mocked(api)

const renderDialog = (email = 'ada@example.com') => {
  const onClose = vi.fn()
  render(<FeedbackDialog defaultEmail={email} onClose={onClose} />)
  return onClose
}
const type = (text: string) =>
  fireEvent.change(screen.getByLabelText(/message/i), {
    target: { value: text },
  })

beforeEach(() => {
  vi.resetAllMocks()
  feat.version = '1.2.3'
  ui.version = 'v1'
})

describe('FeedbackDialog', () => {
  it('pre-fills the reply email and disables Send until there is a message', () => {
    renderDialog()
    expect(screen.getByLabelText(/reply email/i)).toHaveValue('ada@example.com')
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
    type('Hello')
    expect(screen.getByRole('button', { name: /send/i })).toBeEnabled()
  })

  it('requires a valid email', () => {
    renderDialog('')
    type('Hello')
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/reply email/i), {
      target: { value: 'nope' },
    })
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
  })

  it('posts type, message, email and context, then shows success', async () => {
    mocked.submitFeedback.mockResolvedValue(undefined)
    renderDialog()
    fireEvent.change(screen.getByLabelText(/type/i), {
      target: { value: 'bug' },
    })
    type('It broke')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(mocked.submitFeedback).toHaveBeenCalledTimes(1))
    const body = mocked.submitFeedback.mock.calls[0][0]
    expect(body).toMatchObject({
      type: 'bug',
      message: 'It broke',
      reply_email: 'ada@example.com',
    })
    expect(body.context).toMatchObject({ version: '1.2.3' })
    expect(await screen.findByText(/ada@example.com/)).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/thanks/i)
  })

  it('omits the context when the switch is off', async () => {
    mocked.submitFeedback.mockResolvedValue(undefined)
    renderDialog()
    fireEvent.click(screen.getByLabelText(/include page/i))
    type('Hi')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(mocked.submitFeedback).toHaveBeenCalled())
    expect(mocked.submitFeedback.mock.calls[0][0].context).toBeUndefined()
  })

  it('keeps the typed text and shows a message on a rate limit', async () => {
    mocked.submitFeedback.mockRejectedValue({
      isAxiosError: true,
      response: { status: 429 },
    })
    renderDialog()
    type('Keep me')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /too much feedback|later/i,
    )
    expect(screen.getByLabelText(/message/i)).toHaveValue('Keep me')
  })

  it('shows a network error and keeps the text', async () => {
    mocked.submitFeedback.mockRejectedValue(new Error('Network Error'))
    renderDialog()
    type('Keep me')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByLabelText(/message/i)).toHaveValue('Keep me')
  })

  it('closes on Cancel and on Escape', () => {
    const onClose = renderDialog()
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('keeps focus on the email field when the parent re-renders with a new onClose', () => {
    const first = vi.fn()
    const { rerender } = render(
      <FeedbackDialog defaultEmail="a@b.co" onClose={first} />,
    )
    const email = screen.getByLabelText(/reply email/i)
    email.focus()
    const second = vi.fn()
    rerender(<FeedbackDialog defaultEmail="a@b.co" onClose={second} />)
    expect(email).toHaveFocus()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledTimes(1)
  })

  it('truncates the version in the context to 40 characters', async () => {
    feat.version = 'v'.repeat(60)
    mocked.submitFeedback.mockResolvedValue(undefined)
    renderDialog()
    type('Hi')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(mocked.submitFeedback).toHaveBeenCalled())
    expect(
      mocked.submitFeedback.mock.calls[0][0].context?.version,
    ).toHaveLength(40)
  })

  it('ignores a backdrop click while text is typed, closes it when empty', () => {
    const onClose = renderDialog()
    const backdrop = screen.getByRole('dialog').parentElement as HTMLElement
    fireEvent.mouseDown(backdrop)
    expect(onClose).toHaveBeenCalledTimes(1)
    type('work in progress')
    fireEvent.mouseDown(backdrop)
    expect(onClose).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('does not close on Esc or backdrop while sending', async () => {
    mocked.submitFeedback.mockReturnValue(new Promise(() => {}))
    const onClose = renderDialog()
    type('Hi')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    await screen.findByText(/sending/i)
    fireEvent.keyDown(document, { key: 'Escape' })
    fireEvent.mouseDown(screen.getByRole('dialog').parentElement as HTMLElement)
    expect(onClose).not.toHaveBeenCalled()
  })

  it('focuses the Close button on the success screen', async () => {
    mocked.submitFeedback.mockResolvedValue(undefined)
    renderDialog()
    type('Hi')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    const close = await screen.findByRole('button', { name: /close/i })
    await waitFor(() => expect(close).toHaveFocus())
  })

  it('shows the subtitle, placeholder and hints', () => {
    renderDialog()
    expect(
      screen.getByText('Tell us what to fix or build next.'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText(/message/i)).toHaveAttribute(
      'placeholder',
      'What happened, or what would you like to see?',
    )
    expect(screen.getByText("We'll reply to this address.")).toBeInTheDocument()
    expect(
      screen.getByText(
        'Sends the page path, platform version and your browser.',
      ),
    ).toBeInTheDocument()
  })

  it('does not show the email error for an empty untouched field', () => {
    renderDialog('')
    expect(screen.queryByText('Enter a valid email address.')).toBeNull()
  })

  it('shows the email error for a bad non-empty email and ties it to the field', () => {
    renderDialog('')
    const input = screen.getByLabelText(/reply email/i)
    fireEvent.change(input, { target: { value: 'nope' } })
    const err = screen.getByText('Enter a valid email address.')
    expect(input).toHaveAttribute('aria-describedby', err.id)
    fireEvent.change(input, { target: { value: 'a@b.co' } })
    expect(screen.queryByText('Enter a valid email address.')).toBeNull()
  })

  it('shows the email error for an empty field after blur', () => {
    renderDialog('')
    fireEvent.blur(screen.getByLabelText(/reply email/i))
    expect(screen.getByText('Enter a valid email address.')).toBeInTheDocument()
  })

  it('explains why Send is disabled', () => {
    renderDialog()
    expect(screen.getByRole('button', { name: /send/i })).toHaveAttribute(
      'title',
      'Write a message and a valid email',
    )
  })

  it('turns the counter amber from 1800 characters', () => {
    renderDialog()
    type('a'.repeat(1799))
    expect(screen.getByText('1799/2000')).not.toHaveClass(
      'feedback-count--warn',
    )
    type('a'.repeat(1800))
    expect(screen.getByText('1800/2000')).toHaveClass('feedback-count--warn')
  })

  it('uses the v1 shared button classes', () => {
    renderDialog()
    const send = screen.getByRole('button', { name: /send/i })
    expect(send).toHaveClass('btn', 'btn-primary')
    expect(screen.getByRole('button', { name: /cancel/i })).toHaveClass(
      'btn',
      'btn-secondary',
    )
  })

  it('uses the v2 shared button classes', () => {
    ui.version = 'v2'
    renderDialog()
    const send = screen.getByRole('button', { name: /send/i })
    expect(send).toHaveClass('v2-btn', 'v2-btn-primary')
    expect(screen.getByRole('button', { name: /cancel/i })).toHaveClass(
      'v2-btn',
    )
    expect(screen.getByRole('button', { name: /cancel/i })).not.toHaveClass(
      'v2-btn-primary',
    )
  })

  describe('Hebrew', () => {
    it('translates the heading and the type options', async () => {
      await switchLanguage('he')
      renderDialog()
      expect(
        screen.getByRole('heading', { name: 'שליחת משוב' }),
      ).toBeInTheDocument()
      const opts = screen.getAllByRole('option').map((o) => o.textContent)
      expect(opts).toEqual(['באג', 'רעיון', 'שאלה'])
      expect(screen.getByLabelText('אימייל לתשובה')).toHaveAttribute(
        'dir',
        'ltr',
      )
    })

    it('shows the Hebrew rate-limit message on a 429', async () => {
      await switchLanguage('he')
      mocked.submitFeedback.mockRejectedValue({
        isAxiosError: true,
        response: { status: 429 },
      })
      renderDialog()
      fireEvent.change(screen.getByLabelText('הודעה'), {
        target: { value: 'שלום' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'שליחה' }))
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'נשלח יותר מדי משוב לאחרונה. נסו שוב מאוחר יותר.',
      )
    })

    it('puts the email in a ltr <strong> inside the Hebrew confirmation', async () => {
      await switchLanguage('he')
      mocked.submitFeedback.mockResolvedValue(undefined)
      renderDialog()
      fireEvent.change(screen.getByLabelText('הודעה'), {
        target: { value: 'שלום' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'שליחה' }))
      const strong = await screen.findByText('ada@example.com')
      expect(strong.tagName).toBe('STRONG')
      expect(strong).toHaveAttribute('dir', 'ltr')
      expect(screen.getByRole('status')).toHaveTextContent(
        'קיבלנו את המשוב שלכם ונחזור אליכם בכתובת ada@example.com.',
      )
    })
  })

  it('shows the English confirmation with the email in a <strong>', async () => {
    mocked.submitFeedback.mockResolvedValue(undefined)
    renderDialog()
    type('Hi')
    fireEvent.click(screen.getByRole('button', { name: /send/i }))
    const strong = await screen.findByText('ada@example.com')
    expect(strong.tagName).toBe('STRONG')
    expect(screen.getByRole('status')).toHaveTextContent(
      'We got your feedback and will get back to you at ada@example.com.',
    )
  })
})
