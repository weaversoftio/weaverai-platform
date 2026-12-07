import React, { createContext, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

interface UiLinkContextValue {
  externalUiUrl: string | null
  setExternalUiUrl: React.Dispatch<React.SetStateAction<string | null>>
}

const UiLinkContext = createContext<UiLinkContextValue | null>(null)

interface UiLinkProviderProps {
  children: ReactNode
}

export const UiLinkProvider = ({ children }: UiLinkProviderProps) => {
  const [externalUiUrl, setExternalUiUrl] = useState<string | null>(null)

  const value = useMemo(
    () => ({ externalUiUrl, setExternalUiUrl }),
    [externalUiUrl],
  )

  return (
    <UiLinkContext.Provider value={value}>{children}</UiLinkContext.Provider>
  )
}

export const useUiLink = () => {
  const context = useContext(UiLinkContext)
  if (!context) {
    throw new Error('useUiLink must be used within UiLinkProvider')
  }
  return context
}
