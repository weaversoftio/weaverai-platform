import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from 'react'
import './ConfirmDialog.css'

interface ConfirmOptions {
  title?: string
  message?: string
  confirmLabel?: string
  cancelLabel?: string
  danger?: boolean
  lang?: string
  dir?: 'ltr' | 'rtl'
}

interface ConfirmState {
  title: string
  message: string
  confirmLabel: string
  cancelLabel: string
  danger: boolean
  lang?: string
  dir?: 'ltr' | 'rtl'
}

type ConfirmFn = (opts?: ConfirmOptions) => Promise<boolean>

const ConfirmContext = createContext<ConfirmFn | null>(null)

interface ConfirmProviderProps {
  children: React.ReactNode
}

/**
 * Promise-based confirm dialog replacing window.confirm().
 *
 *   const confirm = useConfirm()
 *   if (!(await confirm({ title, message, confirmLabel, danger }))) return
 */
export const ConfirmProvider = ({ children }: ConfirmProviderProps) => {
  const [state, setState] = useState<ConfirmState | null>(null) // { title, message, confirmLabel, cancelLabel, danger }
  const resolverRef = useRef<((value: boolean) => void) | null>(null)

  const confirm = useCallback<ConfirmFn>(
    (opts = {}) =>
      new Promise<boolean>((resolve) => {
        resolverRef.current = resolve
        setState({
          title: opts.title || 'Are you sure?',
          message: opts.message || '',
          confirmLabel: opts.confirmLabel || 'Confirm',
          cancelLabel: opts.cancelLabel || 'Cancel',
          danger: !!opts.danger,
          lang: opts.lang,
          dir: opts.dir,
        })
      }),
    [],
  )

  const settle = useCallback((value: boolean) => {
    if (resolverRef.current) resolverRef.current(value)
    resolverRef.current = null
    setState(null)
  }, [])

  useEffect(() => {
    if (!state) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') settle(false)
      else if (e.key === 'Enter') settle(true)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [state, settle])

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {state && (
        <div
          className="confirm-overlay"
          lang={state.lang}
          dir={state.dir}
          onClick={() => settle(false)}
        >
          <div
            className="confirm-dialog"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="confirm-title">{state.title}</h3>
            {state.message && (
              <p className="confirm-message">{state.message}</p>
            )}
            <div className="confirm-actions">
              <button
                type="button"
                className="confirm-btn confirm-btn-cancel"
                onClick={() => settle(false)}
              >
                {state.cancelLabel}
              </button>
              <button
                type="button"
                className={`confirm-btn ${state.danger ? 'confirm-btn-danger' : 'confirm-btn-primary'}`}
                onClick={() => settle(true)}
                autoFocus
              >
                {state.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      )}
    </ConfirmContext.Provider>
  )
}

export const useConfirm = (): ConfirmFn => {
  const ctx = useContext(ConfirmContext)
  if (!ctx) throw new Error('useConfirm must be used within a ConfirmProvider')
  return ctx
}

export default ConfirmProvider
