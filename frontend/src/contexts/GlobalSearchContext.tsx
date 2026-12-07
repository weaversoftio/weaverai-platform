import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react'
import { useNavigate } from 'react-router-dom'
import { useFeatures } from './FeaturesContext'
import GlobalSearchOverlay from '../components/GlobalSearch/GlobalSearchOverlay'

interface GlobalSearchValue {
  open: () => void
}

const GlobalSearchContext = createContext<GlobalSearchValue>({
  open: () => {},
})

export function GlobalSearchProvider({ children }: { children: ReactNode }) {
  const { globalSearchEnabled } = useFeatures()
  const [isOpen, setIsOpen] = useState(false)
  const navigate = useNavigate()

  const open = useCallback(() => setIsOpen(true), [])
  const close = useCallback(() => setIsOpen(false), [])

  useEffect(() => {
    if (!globalSearchEnabled) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return
      const key = event.key.toLowerCase()
      if (key === 'f' || key === 'k') {
        event.preventDefault()
        setIsOpen((prev) => !prev)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [globalSearchEnabled])

  return (
    <GlobalSearchContext.Provider value={{ open }}>
      {children}
      {globalSearchEnabled && isOpen && (
        <GlobalSearchOverlay onClose={close} onNavigate={navigate} />
      )}
    </GlobalSearchContext.Provider>
  )
}

export function useGlobalSearch(): GlobalSearchValue {
  return useContext(GlobalSearchContext)
}
