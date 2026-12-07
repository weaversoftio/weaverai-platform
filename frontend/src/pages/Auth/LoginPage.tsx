import React, { useEffect, useState } from 'react'

import {
  login,
  getMe,
  getAuthConfig,
  startSsoLogin,
} from '../../services/authApi'
import { useTranslation } from 'react-i18next'
import { LanguageSwitcher, useDocumentLanguage } from '@/i18n'

import './LoginPage.css'

const SSO_AUTO_KEY = 'waip_sso_auto_redirect_at'
const SSO_AUTO_COOLDOWN_MS = 15000

interface LoginAuthConfig {
  sso_enabled: boolean
  local_login_enabled: boolean
}

interface LoginPageProps {
  onAuth?: (info?: {
    user?: any
    role?: string
    [key: string]: unknown
  }) => void
}

function LoginPage({ onAuth }: LoginPageProps) {
  const { t } = useTranslation()
  useDocumentLanguage()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [authConfig, setAuthConfig] = useState<LoginAuthConfig>({
    sso_enabled: false,
    local_login_enabled: true,
  })
  const [configLoading, setConfigLoading] = useState(true)

  useEffect(() => {
    getAuthConfig()
      .then((cfg) =>
        setAuthConfig({
          sso_enabled: cfg.sso_enabled === true,
          local_login_enabled: cfg.local_login_enabled !== false,
        }),
      )
      .catch(() =>
        setAuthConfig({
          sso_enabled: false,
          local_login_enabled: true,
        }),
      )
      .finally(() => setConfigLoading(false))
  }, [])

  useEffect(() => {
    document.title = t('auth.login.docTitle')
  }, [t])

  // Keycloak configured: skip this page and go straight to Keycloak.
  // `?local=1` keeps the local form reachable (break-glass), and a recent
  // attempt is not repeated so a failed round trip can't loop.
  const ssoOnly =
    !configLoading &&
    authConfig.sso_enabled &&
    new URLSearchParams(window.location.search).get('local') !== '1'
  const [autoSso] = useState(() => {
    try {
      const at = Number(sessionStorage.getItem(SSO_AUTO_KEY) || 0)
      return Date.now() - at > SSO_AUTO_COOLDOWN_MS
    } catch {
      return true
    }
  })
  const redirectingToSso = ssoOnly && autoSso

  useEffect(() => {
    if (!redirectingToSso) return
    try {
      sessionStorage.setItem(SSO_AUTO_KEY, String(Date.now()))
    } catch {
      /* ignore */
    }
    startSsoLogin('/login')
  }, [redirectingToSso])

  const finishAuth = async (loginRes: any) => {
    const role = loginRes?.role || null
    const user = loginRes?.user || null
    let finalRole = role
    let finalUser = user
    if (!finalRole || !finalUser) {
      try {
        const me = await getMe()
        finalRole = me?.role || finalRole
        finalUser = me?.user || finalUser
      } catch {
        // Allow login even if /me fails
      }
    }
    onAuth?.({
      loading: false,
      isAuthenticated: true,
      role: finalRole,
      user: finalUser,
    })
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      const loginRes = await login(username, password)
      await finishAuth(loginRes)
    } catch (err) {
      setError(
        (err as any)?.response?.data?.detail ||
          (err as any)?.message ||
          t('auth.login.failed'),
      )
    } finally {
      setSubmitting(false)
    }
  }

  const handleSso = () => {
    setError(null)
    startSsoLogin('/login')
  }

  const showSso = authConfig.sso_enabled === true
  const showLocal = authConfig.local_login_enabled !== false

  const form = configLoading ? (
    <div className="login-hint">{t('auth.login.loadingOptions')}</div>
  ) : (
    <>
      {showSso && (
        <>
          <button
            type="button"
            className="login-button login-button-sso"
            disabled={submitting}
            onClick={handleSso}
          >
            {t('auth.login.signInWithSso')}
          </button>
          {showLocal && (
            <div className="login-divider">
              {t('auth.login.orLocalAccount')}
            </div>
          )}
        </>
      )}

      {showLocal && (
        <form className="login-form" onSubmit={handleSubmit}>
          <label className="login-label" htmlFor="username">
            {t('auth.login.username')}
          </label>
          <input
            id="username"
            dir="ltr"
            className="login-input"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            disabled={submitting}
            required
          />

          <label className="login-label" htmlFor="password">
            {t('auth.login.password')}
          </label>
          <input
            id="password"
            dir="ltr"
            className="login-input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            disabled={submitting}
            required
          />

          {error && (
            <div className="login-error" dir="auto">
              {error}
            </div>
          )}

          <button className="login-button" type="submit" disabled={submitting}>
            {submitting
              ? t('auth.login.signingIn')
              : t('auth.login.signInLocally')}
          </button>
        </form>
      )}

      {!showLocal && !showSso && (
        <div className="login-error">{t('auth.login.noMethods')}</div>
      )}

      {!showLocal && error && (
        <div className="login-error" dir="auto">
          {error}
        </div>
      )}
    </>
  )

  if (redirectingToSso) {
    return (
      <div className="login-page">
        <div className="login-hint">{t('auth.login.loadingOptions')}</div>
      </div>
    )
  }

  return (
    <div className="login-page login-page--standard">
      <div className="login-lang">
        <LanguageSwitcher />
      </div>
      <div className="login-standard-shell">
        <div className="login-brand">
          <img src="/brand-logo.png" alt={t('auth.login.logoAlt')} />
          <span className="login-brand-by">{t('auth.login.byline')}</span>
        </div>
        <div className="login-card">
          <h1 className="login-sr-only">{t('auth.login.title')}</h1>
          {form}
          {showLocal && (
            <div className="login-hint">{t('auth.login.localHint')}</div>
          )}
        </div>
      </div>
    </div>
  )
}

export default LoginPage
