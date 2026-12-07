import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { defaultUiRedirect } from './v2/uiBase'
import { initI18n } from './i18n'
import './styles/tokens.css'
import './styles/main.css'

// v2 is the default design: first visits to the classic URLs (including `/`)
// are sent to /v2, unless the user picked V1 with the switch.
const { pathname, search, hash } = window.location
const redirectTo = defaultUiRedirect(pathname, search, hash)

if (redirectTo) {
  window.location.replace(redirectTo)
} else {
  // Texts are ready before the first paint (no English flash for a Hebrew
  // visitor). A failed or slow Hebrew chunk means English, and even if init
  // itself fails the app still renders.
  void initI18n()
    .catch(() => {})
    .finally(() => {
      ReactDOM.createRoot(
        document.getElementById('root') as HTMLElement,
      ).render(
        <React.StrictMode>
          <App />
        </React.StrictMode>,
      )
    })
}
