import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { Trans, useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { submitFeedback, type FeedbackType } from '../../services/api'
import { useFeatures } from '../../contexts/FeaturesContext'
import { currentUiVersion } from '../../v2/uiBase'
import './FeedbackDialog.css'

const MAX = 2000
const WARN_AT = 1800
const EMAIL_RE = /^[^\s@<>",;]+@[^\s@<>",;]+\.[^\s@<>",;]+$/

const TYPES: FeedbackType[] = ['bug', 'idea', 'question']

const errorText = (err: unknown, t: TFunction): string => {
  if (
    axios.isAxiosError(err) ||
    (err as { isAxiosError?: boolean })?.isAxiosError
  ) {
    const status = (err as { response?: { status?: number } }).response?.status
    if (status === 429) return t('shell.feedback.errors.rateLimit')
    if (status === 422) return t('shell.feedback.errors.validation')
    if (status) return t('shell.feedback.errors.server')
  }
  return t('shell.feedback.errors.network')
}

interface Props {
  defaultEmail: string
  onClose: () => void
}

/** Modal form: type, message, reply email and optional page/version/browser context. */
const FeedbackDialog = ({ defaultEmail, onClose }: Props) => {
  const { t } = useTranslation()
  const { platformVersion } = useFeatures()
  const [type, setType] = useState<FeedbackType>('idea')
  const [message, setMessage] = useState('')
  const [email, setEmail] = useState(defaultEmail)
  const [emailTouched, setEmailTouched] = useState(false)
  const [withContext, setWithContext] = useState(true)
  const [sending, setSending] = useState(false)
  const [sentTo, setSentTo] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const messageRef = useRef<HTMLTextAreaElement>(null)

  const closeRef = useRef<HTMLButtonElement>(null)
  const sendingRef = useRef(false)
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
    sendingRef.current = sending
  })
  useEffect(() => {
    if (sentTo) closeRef.current?.focus()
  }, [sentTo])

  useEffect(() => {
    messageRef.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !sendingRef.current) onCloseRef.current()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const trimmed = message.trim()
  const valid =
    trimmed.length > 0 && trimmed.length <= MAX && EMAIL_RE.test(email.trim())

  const emailOk = EMAIL_RE.test(email.trim())
  const showEmailError = (emailTouched || email.trim() !== '') && !emailOk

  const isV2 = currentUiVersion() === 'v2'
  const btnClass = isV2 ? 'v2-btn' : 'btn btn-secondary'
  const primaryClass = isV2 ? 'v2-btn v2-btn-primary' : 'btn btn-primary'

  const send = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!valid || sending) return
    setSending(true)
    setError(null)
    try {
      await submitFeedback({
        type,
        message: trimmed,
        reply_email: email.trim(),
        ...(withContext
          ? {
              context: {
                page: window.location.pathname.slice(0, 200),
                version: (platformVersion ?? '').slice(0, 40),
                browser: navigator.userAgent.slice(0, 200),
              },
            }
          : {}),
      })
      setSentTo(email.trim())
    } catch (err) {
      setError(errorText(err, t))
    } finally {
      setSending(false)
    }
  }

  return (
    <div
      className="feedback-backdrop"
      onMouseDown={() => {
        if (!sending && !trimmed) onClose()
      }}
    >
      <div
        className="feedback-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={t('shell.feedback.title')}
        onMouseDown={(e) => e.stopPropagation()}
      >
        {sentTo ? (
          <div role="status" className="feedback-done">
            <svg
              className="feedback-done-icon"
              width="40"
              height="40"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="11" fill="#4caf50" />
              <path
                d="M7 12.5l3.2 3.2L17 8.8"
                stroke="#fff"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <h3>{t('shell.feedback.thanks')}</h3>
            <p>
              <Trans
                i18nKey="shell.feedback.sentConfirmation"
                values={{ email: sentTo }}
                components={{ strong: <strong dir="ltr" /> }}
              />
            </p>
            <button
              type="button"
              ref={closeRef}
              className={btnClass}
              onClick={onClose}
            >
              {t('shell.feedback.close')}
            </button>
          </div>
        ) : (
          <form onSubmit={send}>
            <h3>{t('shell.feedback.title')}</h3>
            <p className="feedback-subtitle">{t('shell.feedback.lead')}</p>
            <label htmlFor="fb-type">{t('shell.feedback.type')}</label>
            <select
              id="fb-type"
              value={type}
              onChange={(e) => setType(e.target.value as FeedbackType)}
            >
              {TYPES.map((id) => (
                <option key={id} value={id}>
                  {t(`shell.feedback.types.${id}`)}
                </option>
              ))}
            </select>
            <label htmlFor="fb-message">{t('shell.feedback.message')}</label>
            <textarea
              id="fb-message"
              ref={messageRef}
              rows={6}
              maxLength={MAX}
              value={message}
              placeholder={t('shell.feedback.messagePlaceholder')}
              onChange={(e) => setMessage(e.target.value)}
            />
            <div
              className={
                message.length >= WARN_AT
                  ? 'feedback-count feedback-count--warn'
                  : 'feedback-count'
              }
            >
              {message.length}/{MAX}
            </div>
            <label htmlFor="fb-email">{t('shell.feedback.replyEmail')}</label>
            <input
              id="fb-email"
              type="email"
              dir="ltr"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              onBlur={() => setEmailTouched(true)}
              placeholder={t('shell.feedback.emailPlaceholder')}
              aria-invalid={showEmailError || undefined}
              aria-describedby={
                showEmailError ? 'fb-email-error' : 'fb-email-hint'
              }
            />
            {showEmailError ? (
              <div id="fb-email-error" className="feedback-field-error">
                {t('shell.feedback.emailError')}
              </div>
            ) : (
              <div id="fb-email-hint" className="feedback-hint">
                {t('shell.feedback.emailHint')}
              </div>
            )}
            <label className="feedback-check">
              <input
                type="checkbox"
                checked={withContext}
                onChange={(e) => setWithContext(e.target.checked)}
              />
              {t('shell.feedback.includeContext')}
            </label>
            <div className="feedback-hint feedback-hint--check">
              {t('shell.feedback.includeContextHint')}
            </div>
            {error && (
              <div role="alert" className="feedback-error">
                {error}
              </div>
            )}
            <div className="feedback-actions">
              <button type="button" className={btnClass} onClick={onClose}>
                {t('shell.feedback.cancel')}
              </button>
              <button
                type="submit"
                className={primaryClass}
                disabled={!valid || sending}
                title={
                  valid || sending
                    ? undefined
                    : t('shell.feedback.sendDisabledTitle')
                }
              >
                {sending
                  ? t('shell.feedback.sending')
                  : t('shell.feedback.send')}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}

export default FeedbackDialog
