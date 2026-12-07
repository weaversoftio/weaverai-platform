import { useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocaleScope } from '@/i18n'
import {
  useGlobalSearchIndex,
  type SearchItem,
} from '@/hooks/useGlobalSearchIndex'
import './GlobalSearchOverlay.css'

interface GlobalSearchOverlayProps {
  onClose: () => void
  onNavigate: (path: string) => void
}

// The index hook labels items in English; map the known ones to locale keys.
const TYPE_KEYS = {
  Cluster: 'shell.search.types.cluster',
  Database: 'shell.search.types.database',
  Service: 'shell.search.types.service',
  'Model deployment': 'shell.search.types.modelDeployment',
  Serving: 'shell.search.types.serving',
  Category: 'shell.search.types.category',
  Component: 'shell.search.types.component',
  Skill: 'shell.search.types.skill',
} as const

const typeLabel = (
  t: (key: (typeof TYPE_KEYS)[keyof typeof TYPE_KEYS]) => string,
  type: string,
) =>
  Object.prototype.hasOwnProperty.call(TYPE_KEYS, type)
    ? t(TYPE_KEYS[type as keyof typeof TYPE_KEYS])
    : type

const score = (item: SearchItem, query: string): number => {
  const label = item.label.toLowerCase()
  if (label.startsWith(query)) return 3
  if (label.includes(query)) return 2
  if (item.keywords.toLowerCase().includes(query)) return 1
  return 0
}

const GlobalSearchOverlay = ({
  onClose,
  onNavigate,
}: GlobalSearchOverlayProps) => {
  const { t } = useTranslation()
  const scope = useLocaleScope()
  const { getIndex } = useGlobalSearchIndex()
  const [items, setItems] = useState<SearchItem[]>([])
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let cancelled = false
    getIndex().then((result) => {
      if (!cancelled) setItems(result)
    })
    return () => {
      cancelled = true
    }
  }, [getIndex])

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  const results = useMemo(() => {
    const trimmed = query.trim().toLowerCase()
    if (!trimmed) return items.slice(0, 20)
    return items
      .map((item) => ({ item, rank: score(item, trimmed) }))
      .filter((r) => r.rank > 0)
      .sort((a, b) => b.rank - a.rank)
      .slice(0, 20)
      .map((r) => r.item)
  }, [items, query])

  useEffect(() => {
    setActiveIndex(0)
  }, [results.length, query])

  const go = (item: SearchItem) => {
    onNavigate(item.path)
    onClose()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      onClose()
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((prev) => Math.min(prev + 1, results.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((prev) => Math.max(prev - 1, 0))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const item = results[activeIndex]
      if (item) go(item)
    }
  }

  return (
    <div
      className="global-search-overlay"
      lang={scope.lang}
      dir={scope.dir}
      onClick={onClose}
    >
      <div
        className="global-search-dialog"
        role="dialog"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        <input
          ref={inputRef}
          className="global-search-input"
          type="text"
          placeholder={t('shell.search.placeholder')}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={handleKeyDown}
        />
        <div className="global-search-results">
          {results.length === 0 && (
            <div className="global-search-empty">
              {t('shell.search.noMatches')}
            </div>
          )}
          {results.map((item, index) => (
            <div
              key={item.id}
              className={`global-search-result${index === activeIndex ? ' active' : ''}`}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => go(item)}
            >
              <span className="global-search-result-type">
                {typeLabel(t, item.type)}
              </span>
              <span className="global-search-result-label" dir="auto">
                {item.label}
              </span>
              {item.sublabel && (
                <span className="global-search-result-sublabel" dir="auto">
                  {item.sublabel}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export default GlobalSearchOverlay
