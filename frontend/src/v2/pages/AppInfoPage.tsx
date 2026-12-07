import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  getCommonBsComponentDeploymentInfo,
  ensureServiceHttpRoute,
  getDatabaseDeploymentInfo,
  ensureDatabaseHttpRoute,
  getComponentDeploymentInfo,
  ensureComponentHttpRoute,
  getGatewayComponentDeploymentInfo,
  ensureGatewayHttpRoute,
  getCommonBsComponentStatus,
  getCommonBsPodLogs,
  getCommonBsPodDiagnosis,
  getDatabasePodDiagnosis,
  getComponentPodDiagnosis,
  getGatewayPodDiagnosis,
  getDatabasePodLogs,
  getComponentPodLogs,
  getGatewayPodLogs,
  setCommonBsCredentialsUrl,
  setDatabaseCredentialsUrl,
  setComponentCredentialsUrl,
  setGatewayCredentialsUrl,
  getDatabaseStatus,
  getComponentStatus,
  getGatewayComponentStatus,
  restartCommonBsComponent,
  restartComponent,
  restartGatewayComponent,
  uninstallCommonBsComponent,
  uninstallDatabase,
  uninstallComponent,
  uninstallGatewayComponent,
} from '@/services/api'
import { Skeleton } from '../Skeleton'
import PodList from '../PodList'
import PodResources from '../PodResources'
import AppHistory from '../AppHistory'
import AppStorage from '../AppStorage'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import PodLogsModal, { type PodLogsResponse } from '../PodLogsModal'
import PodDiagnosisModal from '../PodDiagnosisModal'
import { buildBasicPodQuestion, buildPodQuestion } from '../podQuestion'
import { podLevel } from '../podHealth'
import { useFeatures } from '@/contexts/FeaturesContext'
import { appDescription, appDisplayName } from '@/utils/appDisplayName'
import { useAuth } from '@/auth/AuthContext'
import { useCatalogData } from '@/contexts/CatalogDataContext'
import { useAssistant } from '@/contexts/AssistantContext'
import CredentialsLink from '../CredentialsLink'
import {
  IconAppWindow,
  IconArrowUpRight,
  IconRefresh,
  IconSettings,
  IconTrash,
} from '../icons'
import McpEntryDetail from '@/pages/Categories/Mcp/McpEntryDetail'
import { getErrorMessage } from '@/utils/errors'
import type {
  CatalogComponent,
  DeploymentInfo,
  Pod,
  PodDiagnosis,
} from '@/types/domain'
import '@/pages/Cluster/Page.css'

export type AppKind = 'services' | 'databases' | 'categories' | 'gateway'

interface Api {
  info: (name: string) => Promise<DeploymentInfo>
  route: (name: string) => Promise<{ url?: string }>
  status: (name: string) => Promise<CatalogComponent | null>
  logoPrefix: string
  setCredentials: (
    name: string,
    url: string | null,
  ) => Promise<{
    credentials_url: string | null
    credentials_url_source: string | null
  }>
  /** Absent for kinds the backend has no restart route for (databases). */
  restart?: (name: string) => Promise<unknown>
  uninstall: (name: string) => Promise<unknown>
  logs: (
    name: string,
    pod: string,
    ns: string | null,
    tail: number,
  ) => Promise<PodLogsResponse>
  diagnosis: (
    name: string,
    pod: string,
    ns: string | null,
  ) => Promise<PodDiagnosis>
}

const APIS: Record<AppKind, Api> = {
  services: {
    info: getCommonBsComponentDeploymentInfo,
    route: ensureServiceHttpRoute,
    status: getCommonBsComponentStatus,
    logoPrefix: '/api/common-bs/components',
    setCredentials: setCommonBsCredentialsUrl,
    restart: restartCommonBsComponent,
    uninstall: (n) => uninstallCommonBsComponent(n),
    logs: getCommonBsPodLogs,
    diagnosis: getCommonBsPodDiagnosis,
  },
  databases: {
    info: getDatabaseDeploymentInfo,
    route: ensureDatabaseHttpRoute,
    status: getDatabaseStatus,
    logoPrefix: '/api/databases',
    setCredentials: setDatabaseCredentialsUrl,
    uninstall: (n) => uninstallDatabase(n),
    logs: getDatabasePodLogs,
    diagnosis: getDatabasePodDiagnosis,
  },
  categories: {
    info: getComponentDeploymentInfo,
    route: ensureComponentHttpRoute,
    status: getComponentStatus,
    logoPrefix: '/api/components',
    setCredentials: setComponentCredentialsUrl,
    restart: restartComponent,
    uninstall: (n) => uninstallComponent(n),
    logs: getComponentPodLogs,
    diagnosis: getComponentPodDiagnosis,
  },
  gateway: {
    info: getGatewayComponentDeploymentInfo,
    route: ensureGatewayHttpRoute,
    status: getGatewayComponentStatus,
    logoPrefix: '/api/gateway/components',
    setCredentials: setGatewayCredentialsUrl,
    restart: restartGatewayComponent,
    uninstall: (n) => uninstallGatewayComponent(n),
    logs: getGatewayPodLogs,
    diagnosis: getGatewayPodDiagnosis,
  },
}

const normalizeUiProtocol = (rawUrl: string): string => {
  try {
    const parsed = new URL(rawUrl)
    parsed.protocol = window.location.protocol || parsed.protocol
    return parsed.toString()
  } catch {
    return rawUrl
  }
}

type Health = 'green' | 'yellow' | 'red'

/**
 * Derived from the pod list (the API has no overall "ready" flag):
 * red = a pod is failing, green = every live pod is Running and fully ready,
 * yellow = anything else (Pending, partly ready). Finished Job pods are ignored.
 */
const healthOf = (info: DeploymentInfo): { level: Health; label: string } => {
  const levels = (info.pods ?? []).map(podLevel).filter((l) => l !== 'done')
  if (levels.includes('red')) return { level: 'red', label: 'Failing' }
  return levels.length > 0 && levels.every((l) => l === 'green')
    ? { level: 'green', label: 'Ready' }
    : { level: 'yellow', label: 'Starting' }
}

// Gateway components have no separate management page.
const manageLink = (
  kind: AppKind,
  name: string,
  category?: string,
): string | null => {
  const n = name.toLowerCase()
  if (kind === 'services') return `/services/${n}/app`
  if (kind === 'databases') return `/databases/${n}/app`
  if (kind === 'categories') return `/categories/${category}/${n}/app`
  return null
}

interface Props {
  kind: AppKind
}

/** v2 replacement for the iframe app pages: show app info + a link out. */
export default function AppInfoPage({ kind }: Props) {
  const { componentName = '', category } = useParams()
  const { vaultwardenUrl } = useFeatures()
  const { isAdmin } = useAuth()
  const confirm = useConfirm()
  const { enabled: assistantEnabled, askAssistant } = useAssistant()
  const { componentsWithUI } = useCatalogData()
  // The sidebar already loaded this app's name, version, category, namespace,
  // logo and has_ui: draw the card from it at once and only wait for the pods.
  const seed = useMemo(() => {
    if (kind !== 'categories') return null
    const lower = componentName.toLowerCase()
    return componentsWithUI.find((c) => c.name.toLowerCase() === lower) ?? null
  }, [kind, componentName, componentsWithUI])
  const seedRef = useRef(seed)
  useEffect(() => {
    seedRef.current = seed
  }, [seed])

  const [podsLoading, setPodsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notInstalled, setNotInstalled] = useState(false)
  const [info, setInfo] = useState<DeploymentInfo | null>(null)
  const [meta, setMeta] = useState<CatalogComponent | null>(seed)
  const [metaLoading, setMetaLoading] = useState(true)
  const [logsPod, setLogsPod] = useState<Pod | null>(null)
  const [whyPod, setWhyPod] = useState<Pod | null>(null)
  const [askingPod, setAskingPod] = useState<string | null>(null)
  const [opening, setOpening] = useState(false)
  const [openError, setOpenError] = useState<string | null>(null)
  const [restarting, setRestarting] = useState(false)
  const [restartError, setRestartError] = useState<string | null>(null)
  const [restartNote, setRestartNote] = useState<string | null>(null)
  const [uninstalling, setUninstalling] = useState(false)
  const [uninstallError, setUninstallError] = useState<string | null>(null)
  const [uninstallNote, setUninstallNote] = useState<string | null>(null)
  const [historyKey, setHistoryKey] = useState(0)

  const isMcp = kind === 'categories' && category === 'mcp'

  // Page load only reads status. The app's route/URL is resolved on click, so
  // a gateway/route problem never blocks the info view. Pods and metadata load
  // in parallel; has_ui comes with the metadata (no separate variables call).
  useEffect(() => {
    if (isMcp || !componentName) return
    let cancelled = false
    const api = APIS[kind]
    ;(async () => {
      setPodsLoading(true)
      setError(null)
      setNotInstalled(false)
      setInfo(null)
      setMetaLoading(true)
      setMeta(seedRef.current)
      setOpenError(null)
      try {
        // This app's catalog metadata (logo, credentials, ...) is best-effort:
        // on failure the card keeps whatever the sidebar already provided.
        api
          .status(componentName)
          .then((s) => {
            if (cancelled || !s) return
            setMeta((prev) => ({ ...(prev ?? {}), ...s }) as CatalogComponent)
          })
          .catch(() => {})
          .finally(() => {
            if (!cancelled) setMetaLoading(false)
          })
        const dep = await api.info(componentName)
        if (cancelled) return
        if (!dep || !dep.pods || dep.pods.length === 0) {
          setNotInstalled(true)
          return
        }
        setInfo(dep)
      } catch (err) {
        if (!cancelled) setError(getErrorMessage(err, 'Failed to load status.'))
      } finally {
        if (!cancelled) setPodsLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [kind, componentName, isMcp])

  const openApp = async () => {
    setOpening(true)
    setOpenError(null)
    // Open the tab synchronously (popup blockers), point it at the URL after.
    const tab = window.open('', '_blank')
    if (tab) tab.opener = null
    try {
      const route = await APIS[kind].route(componentName)
      if (!route.url) throw new Error('No UI URL available.')
      const url = normalizeUiProtocol(route.url)
      if (tab) tab.location.href = url
      else window.open(url, '_blank', 'noopener,noreferrer')
    } catch (err) {
      tab?.close()
      setOpenError(
        getErrorMessage(
          err,
          'Could not create external access. Ensure Gateway is installed.',
        ),
      )
    } finally {
      setOpening(false)
    }
  }

  const restartApp = async () => {
    const restart = APIS[kind].restart
    if (!restart) return
    const ok = await confirm({
      title: 'Are you sure?',
      message: `Restart ${componentName}? Its pods are recreated and the app is briefly unavailable.`,
      confirmLabel: 'Restart',
      danger: true,
    })
    if (!ok) return
    setRestarting(true)
    setRestartError(null)
    setRestartNote(null)
    try {
      await restart(componentName)
      setRestartNote('Restart requested.')
      setHistoryKey((k) => k + 1)
      try {
        const dep = await APIS[kind].info(componentName)
        if (dep?.pods?.length) setInfo(dep)
      } catch {
        // The restart went through; the pod list just stays as it was.
      }
    } catch (err) {
      setRestartError(getErrorMessage(err, 'Failed to restart.'))
    } finally {
      setRestarting(false)
    }
  }

  const uninstallApp = async () => {
    const ok = await confirm({
      title: 'Uninstall this app?',
      message: `Uninstall ${componentName}? It is stopped and removed from the cluster. Stored data volumes are usually kept, so a reinstall can reuse them. Take a backup first if you need a copy.`,
      confirmLabel: 'Uninstall',
      danger: true,
    })
    if (!ok) return
    setUninstalling(true)
    setUninstallError(null)
    setUninstallNote(null)
    try {
      await APIS[kind].uninstall(componentName)
      setUninstallNote('Uninstall requested.')
      setHistoryKey((k) => k + 1)
      try {
        const dep = await APIS[kind].info(componentName)
        if (dep) setInfo(dep)
      } catch {
        // The uninstall went through; the pod list may already be gone.
      }
    } catch (err) {
      setUninstallError(getErrorMessage(err, 'Failed to uninstall.'))
    } finally {
      setUninstalling(false)
    }
  }

  const uninstallButton = isAdmin && (
    <button
      type="button"
      className="v2-btn"
      onClick={uninstallApp}
      disabled={uninstalling}
    >
      <IconTrash />
      {uninstalling ? 'Uninstalling...' : 'Uninstall'}
    </button>
  )

  if (isMcp) return <McpEntryDetail name={componentName} />

  const manage = manageLink(kind, componentName, category)
  const health = info ? healthOf(info) : null
  const logoPath = meta?.logo as string | undefined
  const logoSrc = logoPath
    ? /^https?:\/\//.test(logoPath)
      ? logoPath
      : `${APIS[kind].logoPrefix}/${encodeURIComponent(meta?.name ?? componentName)}/logo`
    : null
  const title = appDisplayName(componentName, meta?.app_name)
  const description = appDescription(meta?.description)
  // Ask straight from a pod row: read the same diagnosis the Why? panel shows so
  // the question is as detailed; fall back to the row's own data if that fails.
  const askAboutPod = async (pod: Pod) => {
    setAskingPod(pod.name)
    const ns = pod.namespace ?? info?.namespace ?? null
    try {
      let question: string
      try {
        const diagnosis = await APIS[kind].diagnosis(
          componentName,
          pod.name,
          ns,
        )
        question = buildPodQuestion({ app: title, diagnosis })
      } catch {
        question = buildBasicPodQuestion({
          app: title,
          pod: { ...pod, namespace: ns },
        })
      }
      askAssistant(question)
    } finally {
      setAskingPod(null)
    }
  }
  // Version and Category come from the status request, which can finish after
  // the pods: keep their tiles visible as placeholders until then.
  const metaPending = metaLoading && !meta
  // Something to draw: sidebar data or status metadata or the pods themselves.
  const known = Boolean(meta) || Boolean(info)
  const showSkeleton = podsLoading && !known
  const showNotInstalled = !podsLoading && notInstalled
  const showError = !podsLoading && Boolean(error)
  const showCard = known && !notInstalled && !error
  // has_ui rides along with the metadata. Unknown once the status call has
  // settled (it failed): show the button and let the click decide.
  const rawHasUi = meta?.has_ui
  const hasUi =
    rawHasUi === undefined
      ? null
      : !(rawHasUi === false || rawHasUi === 'false')
  const uiPending = hasUi === null && metaLoading
  const showOpen = hasUi === true || (hasUi === null && !metaLoading)
  const facts: { label: string; value?: string; fromMeta?: boolean }[] = [
    { label: 'Namespace', value: (info?.namespace ?? meta?.namespace) || '' },
    { label: 'Version', value: meta?.version, fromMeta: true },
    { label: 'Category', value: meta?.category, fromMeta: true },
  ]

  return (
    <div className="page-container v2-app-info">
      {showSkeleton && (
        <section
          className="v2-app-card"
          role="status"
          aria-busy="true"
          aria-label={`Loading ${componentName}`}
        >
          <header className="v2-app-card-head">
            <Skeleton w={48} h={48} radius={8} spinner />
            <div className="v2-app-card-title">
              <h1>{title}</h1>
              <div className="v2-skeleton-lines">
                <Skeleton w="70%" h={12} />
                <Skeleton w="45%" h={12} />
              </div>
            </div>
            <Skeleton w={92} h={28} radius={999} spinner />
          </header>
          <div className="v2-app-grid">
            {[0, 1, 2, 3].map((i) => (
              <div className="v2-app-tile" key={i}>
                <Skeleton w={56} h={10} />
                <Skeleton w="60%" h={16} />
              </div>
            ))}
          </div>
          <div className="v2-app-info-actions">
            <Skeleton w={110} h={40} radius={6} spinner />
            <Skeleton w={64} h={14} />
          </div>
        </section>
      )}

      {showNotInstalled && (
        <div className="empty-state">
          <h1>{title}</h1>
          <p>
            Component is not installed or no pods found. Please install the
            component first.
          </p>
          <div
            className="v2-app-info-actions"
            style={{ justifyContent: 'center', marginTop: 12 }}
          >
            {manage && <Link to={manage}>Go to install &amp; manage</Link>}
            {/* Only for a stuck install: an app whose status is "available" has nothing to remove. */}
            {meta?.status !== 'available' && uninstallButton}
          </div>
          {uninstallError && (
            <div className="error-message">{uninstallError}</div>
          )}
          {uninstallNote && (
            <div role="status" className="v2-res-note">
              {uninstallNote}
            </div>
          )}
        </div>
      )}

      {showNotInstalled && isAdmin && (
        <AppStorage name={componentName} refreshKey={historyKey} />
      )}

      {showError && <div className="error-message">{error}</div>}

      {showCard && (
        <section className="v2-app-card">
          <header className="v2-app-card-head">
            {logoSrc && (
              <img
                className="v2-app-card-logo"
                src={logoSrc}
                alt=""
                onError={(e) => {
                  e.currentTarget.style.display = 'none'
                }}
              />
            )}
            <div className="v2-app-card-title">
              <h1>{title}</h1>
              {description && <p>{description}</p>}
              {!meta && metaLoading && (
                <div className="v2-skeleton-lines">
                  <Skeleton w="70%" h={12} />
                </div>
              )}
            </div>
            {health ? (
              <span className={`v2-status v2-status-${health.level}`}>
                <span className="v2-status-dot" />
                {health.label}
              </span>
            ) : (
              <Skeleton w={92} h={28} radius={999} spinner />
            )}
          </header>

          <div className="v2-app-grid">
            {facts.map(({ label, value, fromMeta }) => {
              if (fromMeta && metaPending) {
                return (
                  <div className="v2-app-tile" key={label}>
                    <span className="v2-app-tile-k">{label}</span>
                    <Skeleton w="55%" h={16} />
                  </div>
                )
              }
              if (!value) return null
              return (
                <div className="v2-app-tile" key={label}>
                  <span className="v2-app-tile-k">{label}</span>
                  <span className="v2-app-tile-v">{value}</span>
                </div>
              )
            })}
          </div>

          {info ? (
            <PodList
              pods={info.pods ?? []}
              onLogs={setLogsPod}
              onWhy={setWhyPod}
              onAsk={assistantEnabled ? askAboutPod : undefined}
              askingPod={askingPod}
            />
          ) : (
            <section
              className="v2-pods"
              role="status"
              aria-busy="true"
              aria-label="Loading pods"
            >
              <div className="v2-pods-head">
                <h2>Pods</h2>
              </div>
              <div className="v2-skeleton-lines">
                <Skeleton w="100%" h={44} radius={6} />
              </div>
            </section>
          )}
          {info && isAdmin && (
            <PodResources
              namespace={info.namespace}
              podNames={(info.pods ?? [])
                .filter((p) => podLevel(p) !== 'done')
                .map((p) => p.name)}
            />
          )}
          {info && isAdmin && (
            <AppHistory name={componentName} refreshKey={historyKey} />
          )}
          {isAdmin && (
            <AppStorage name={componentName} refreshKey={historyKey} />
          )}
          {whyPod && (
            <PodDiagnosisModal
              podName={whyPod.name}
              onClose={() => setWhyPod(null)}
              onAsk={
                assistantEnabled
                  ? (diagnosis) => {
                      askAssistant(buildPodQuestion({ app: title, diagnosis }))
                      setWhyPod(null)
                    }
                  : undefined
              }
              fetchDiagnosis={() =>
                APIS[kind].diagnosis(
                  componentName,
                  whyPod.name,
                  whyPod.namespace ?? info?.namespace ?? null,
                )
              }
            />
          )}
          {logsPod && (
            <PodLogsModal
              podName={logsPod.name}
              onClose={() => setLogsPod(null)}
              fetchLogs={(tail) =>
                APIS[kind].logs(
                  componentName,
                  logsPod.name,
                  logsPod.namespace ?? info?.namespace ?? null,
                  tail,
                )
              }
            />
          )}

          <div className="v2-app-info-actions">
            {uiPending && <Skeleton w={110} h={40} radius={6} spinner />}
            {showOpen && (
              <button
                type="button"
                className="v2-btn v2-btn-primary"
                onClick={openApp}
                disabled={opening}
              >
                <IconAppWindow />
                {opening ? 'Opening...' : 'Open app'}
                {!opening && <IconArrowUpRight size={14} />}
              </button>
            )}
            {manage && (
              <Link to={manage} className="v2-btn">
                <IconSettings />
                Manage
              </Link>
            )}
            {isAdmin && APIS[kind].restart && (
              <button
                type="button"
                className="v2-btn"
                onClick={restartApp}
                disabled={restarting}
              >
                <IconRefresh />
                {restarting ? 'Restarting...' : 'Restart'}
              </button>
            )}
            {uninstallButton}
            <CredentialsLink
              appName={title}
              vaultwardenUrl={vaultwardenUrl}
              current={{
                credentials_url: meta?.credentials_url ?? null,
                credentials_url_source: meta?.credentials_url_source ?? null,
              }}
              canEdit={isAdmin}
              onSave={async (url) => {
                const res = await APIS[kind].setCredentials(componentName, url)
                setMeta((m) =>
                  m
                    ? ({ ...m, ...res } as CatalogComponent)
                    : ({ name: componentName, ...res } as CatalogComponent),
                )
                return res
              }}
            />
          </div>
          {openError && <div className="error-message">{openError}</div>}
          {restartError && <div className="error-message">{restartError}</div>}
          {uninstallError && (
            <div className="error-message">{uninstallError}</div>
          )}
          {uninstallNote && (
            <div role="status" className="v2-res-note">
              {uninstallNote}
            </div>
          )}
          {restartNote && (
            <div role="status" className="v2-res-note">
              {restartNote}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
