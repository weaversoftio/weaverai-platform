import { useTranslation } from 'react-i18next'
import { useGlobalSearch } from '../../contexts/GlobalSearchContext'

const isMac = () => /mac|iphone|ipad/i.test(window.navigator.platform || '')

/** v2 header search box: looks like a field, opens the global search overlay. */
export default function HeaderSearch() {
  const { t } = useTranslation()
  const { open } = useGlobalSearch()
  return (
    <button
      type="button"
      className="topbar-search"
      onClick={open}
      aria-label={t('shell.topbar.search')}
    >
      <svg
        width="16"
        height="16"
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
      >
        <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="1.8" />
        <path
          d="M20 20L16.5 16.5"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
      </svg>
      <span className="topbar-search-text">
        {t('shell.topbar.headerSearchPlaceholder')}
      </span>
      {/* eslint-disable-next-line i18next/no-literal-string -- keyboard shortcut label, same in every language */}
      <kbd className="topbar-search-kbd">{isMac() ? '⌘K' : 'Ctrl K'}</kbd>
    </button>
  )
}
