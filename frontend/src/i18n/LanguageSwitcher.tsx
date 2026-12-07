import { useTranslation } from 'react-i18next'
import { useLanguage } from './useLanguage'
import './LanguageSwitcher.css'

export default function LanguageSwitcher({
  className = '',
}: {
  className?: string
}) {
  const { t } = useTranslation()
  const { language, languages, setLanguage } = useLanguage()
  return (
    <div
      className={`lang-switch ${className}`.trim()}
      role="group"
      aria-label={t('common.language')}
    >
      {languages.map((l) => (
        <button
          key={l.code}
          type="button"
          lang={l.code}
          className="lang-switch-btn"
          aria-pressed={l.code === language}
          onClick={() => void setLanguage(l.code)}
        >
          {l.shortLabel}
        </button>
      ))}
    </div>
  )
}
