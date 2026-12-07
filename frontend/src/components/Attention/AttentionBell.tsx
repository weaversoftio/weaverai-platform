import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { useAssistant } from '@/contexts/AssistantContext'
import { buildAttentionQuestion } from '@/v2/podQuestion'
import { IconBell } from '@/v2/icons'
import { severityOf } from './attentionItems'
import { useAttention } from './useAttention'
import './AttentionBell.css'

/** Top-bar bell: a badge when something needs attention, a panel listing it. */
const AttentionBell = () => {
  const { t } = useTranslation()
  const { items } = useAttention()
  const { enabled: assistantEnabled, askAssistant } = useAssistant()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return undefined
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const count = items.length
  const worst = severityOf(items)
  const label = count
    ? t('shell.attention.summary', { count })
    : t('shell.attention.none')

  return (
    <div className="attention" ref={rootRef}>
      <button
        type="button"
        className="topbar-icon-btn attention-btn"
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={label}
        onClick={() => setOpen((o) => !o)}
      >
        <IconBell size={18} />
        {worst && (
          <span className={`attention-badge attention-badge-${worst}`}>
            {count}
          </span>
        )}
      </button>
      {open && (
        <div
          className="attention-panel"
          role="dialog"
          aria-label={t('shell.attention.heading')}
        >
          <div className="attention-head">{t('shell.attention.heading')}</div>
          {count === 0 ? (
            <p className="attention-empty">{t('shell.attention.empty')}</p>
          ) : (
            <ul className="attention-list">
              {items.map((item) => (
                <li
                  key={item.id}
                  className={`attention-item attention-item-${item.severity}`}
                >
                  <span className="attention-dot" aria-hidden="true" />
                  <div className="attention-text">
                    <span className="attention-title" dir="auto">
                      {item.title}
                    </span>
                    <span className="attention-detail" dir="auto">
                      {item.detail}
                    </span>
                  </div>
                  <div className="attention-actions">
                    {assistantEnabled && (
                      <button
                        type="button"
                        className="attention-link attention-ask"
                        aria-label={t('shell.attention.askAbout', {
                          title: item.title,
                        })}
                        title={t('shell.attention.askTitle')}
                        onClick={() => {
                          askAssistant(buildAttentionQuestion(item))
                          setOpen(false)
                        }}
                      >
                        {t('shell.attention.ask')}
                      </button>
                    )}
                    <Link
                      to={item.to}
                      className="attention-link"
                      aria-label={t('shell.attention.viewItem', {
                        title: item.title,
                      })}
                      onClick={() => setOpen(false)}
                    >
                      {t('shell.attention.view')}
                    </Link>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <Link
            to="/cluster/overview"
            className="attention-foot"
            onClick={() => setOpen(false)}
          >
            {t('shell.attention.openOverview')}
          </Link>
        </div>
      )}
    </div>
  )
}

export default AttentionBell
