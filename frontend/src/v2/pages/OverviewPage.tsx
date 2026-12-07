import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { getClusterOverviewSnapshot, getComponentsWithUI } from '@/services/api'
import { useFeatures } from '@/contexts/FeaturesContext'
import { appDisplayName } from '@/utils/appDisplayName'
import { useAssistant } from '@/contexts/AssistantContext'
import { appHealthDetail } from '@/components/Attention/attentionItems'
import { buildAttentionQuestion } from '../podQuestion'
import { getErrorMessage } from '@/utils/errors'
import { readSidebarCache, writeSidebarCache } from '@/utils/sidebarCache'
import type { CatalogComponent } from '@/types/domain'
import AppCard, { StatusPill } from '../AppCard'
import { LEVEL_ORDER, appPath, type Level } from '../appUi'
import { filterInstalled } from '../installedApps'
import { useAppHealth } from '../useAppHealth'
import { Skeleton } from '../Skeleton'
import StatCard from '../StatCard'
import { useHealthHistory } from '../healthHistory'
import {
  appsTone,
  attentionTone,
  podsTone,
  seriesDomain,
} from '../overviewTone'
import {
  IconActivity,
  IconAlertTriangle,
  IconArrowUpRight,
  IconBox,
  IconClock,
  IconRefresh,
  IconServer,
} from '../icons'
import '@/pages/Cluster/Page.css'

interface PodCounts {
  total: number
  running: number
  pending: number
  failed: number
}
interface NodeResource {
  name?: string
  cpu?: { capacity?: number; allocatable?: number }
  memory?: { capacity?: number; allocatable?: number }
}
interface InfraComponent {
  name?: string
  status?: string
  installed?: boolean
  message?: string
}
interface ClusterSnapshot {
  nodeCount: number
  pods: PodCounts
  nodes: NodeResource[]
  infra: InfraComponent[]
}

const INFRA_GROUPS = [
  { title: 'Gateway', componentName: 'Gateway-Fabric' },
  { title: 'Storage', componentName: 'mayastor' },
  { title: 'Load Balancer', componentName: 'MetalLB' },
]

const num = (v: unknown) => Number(v) || 0

interface RawSnapshot {
  metrics?: { node_count?: unknown; pod_counts?: Record<string, unknown> }
  node_resources?: unknown
  infrastructure_components?: unknown
}

const normalizeSnapshot = (
  raw: RawSnapshot | null | undefined,
): ClusterSnapshot => {
  const m = raw?.metrics ?? {}
  const p = m.pod_counts ?? {}
  return {
    nodeCount: num(m.node_count),
    pods: {
      total: num(p.total),
      running: num(p.running),
      pending: num(p.pending),
      failed: num(p.failed),
    },
    nodes: Array.isArray(raw?.node_resources)
      ? (raw.node_resources as NodeResource[])
      : [],
    infra: Array.isArray(raw?.infrastructure_components)
      ? (raw.infrastructure_components as InfraComponent[])
      : [],
  }
}

const formatBytes = (bytes: number) => {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(
    sizes.length - 1,
    Math.floor(Math.log(bytes) / Math.log(1024)),
  )
  return `${Math.round((bytes / 1024 ** i) * 10) / 10} ${sizes[i]}`
}
const formatCpu = (cores: number) =>
  !Number.isFinite(cores) || cores <= 0
    ? '0m'
    : cores < 1
      ? `${Math.round(cores * 1000)}m`
      : `${Math.round(cores * 10) / 10} cores`

function Bar({
  label,
  used,
  total,
  fmt,
}: {
  label: string
  used: number
  total: number
  fmt: (n: number) => string
}) {
  const pct = total > 0 ? Math.max(0, Math.min(100, (used / total) * 100)) : 0
  return (
    <div className="v2-ov-bar">
      <div className="v2-ov-bar-row">
        <span>{label}</span>
        <span>
          {fmt(used)} / {fmt(total)}
        </span>
      </div>
      <div className="v2-ov-bar-track" role="presentation">
        <div className="v2-ov-bar-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

const infraLevel = (c: InfraComponent | undefined): Level =>
  !c?.installed
    ? 'unknown'
    : c.status === 'green'
      ? 'green'
      : c.status === 'yellow'
        ? 'yellow'
        : c.status === 'red'
          ? 'red'
          : 'unknown'
const infraLabel = (c: InfraComponent | undefined) =>
  !c?.installed
    ? 'Not installed'
    : c.status === 'green'
      ? 'Healthy'
      : c.status === 'yellow'
        ? 'Warning'
        : c.status === 'red'
          ? 'Degraded'
          : 'Unknown'

/** v2 home page: apps first, cluster underneath. */
export default function OverviewPage() {
  const { vaultwardenUrl } = useFeatures()
  const { enabled: assistantEnabled, askAssistant } = useAssistant()
  const [apps, setApps] = useState<CatalogComponent[]>(() =>
    readSidebarCache<CatalogComponent[]>('componentsWithUI', []),
  )
  const [appsLoaded, setAppsLoaded] = useState(() => apps.length > 0)
  const [snapshot, setSnapshot] = useState<ClusterSnapshot | null>(null)
  const [snapshotError, setSnapshotError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  const names = useMemo(() => apps.map((a) => a.name).sort(), [apps])
  const { health, updatedAt, refresh: refreshHealth } = useAppHealth(names)

  const loadSnapshot = useCallback(async () => {
    try {
      setSnapshot(normalizeSnapshot(await getClusterOverviewSnapshot()))
      setSnapshotError(null)
    } catch (err) {
      setSnapshotError(
        (err as { response?: { status?: number } })?.response?.status === 404
          ? 'No cluster connected'
          : getErrorMessage(err, 'Failed to load cluster overview'),
      )
    }
  }, [])

  const loadApps = useCallback(async () => {
    try {
      const installed = filterInstalled(await getComponentsWithUI())
      setApps(installed)
      writeSidebarCache('componentsWithUI', installed)
    } catch {
      /* keep the cached list */
    } finally {
      setAppsLoaded(true)
    }
  }, [])

  useEffect(() => {
    void loadSnapshot()
    void loadApps()
  }, [loadSnapshot, loadApps])

  const refresh = async () => {
    setRefreshing(true)
    try {
      await Promise.all([loadSnapshot(), loadApps(), refreshHealth()])
    } catch {
      /* errors already surfaced per section */
    } finally {
      setRefreshing(false)
    }
  }

  const sortedApps = useMemo(
    () =>
      [...apps].sort((a, b) => {
        const la = health?.[a.name]?.level ?? 'green'
        const lb = health?.[b.name]?.level ?? 'green'
        return (
          LEVEL_ORDER[la] - LEVEL_ORDER[lb] ||
          (a.app_name || a.name).localeCompare(b.app_name || b.name)
        )
      }),
    [apps, health],
  )
  const attention = sortedApps.filter((a) => {
    const lv = health?.[a.name]?.level
    return lv === 'red' || lv === 'yellow'
  })
  const healthy = apps.filter((a) => health?.[a.name]?.level === 'green').length
  const redCount = attention.filter(
    (a) => health?.[a.name]?.level === 'red',
  ).length
  const healthLoaded = appsLoaded && Boolean(health)
  const history = useHealthHistory()
  const agg = history.aggregate
  const trendOf = (what: string) => `${what}, last ${agg.length} readings`
  return (
    <div className="page-container v2-ov">
      <div className="v2-ov-header">
        <h1>Overview</h1>
        <p className="page-description">
          Monitor and manage your AI infrastructure, apps, and workloads
        </p>
        <div className="v2-ov-updated">
          <span className="v2-ov-updated-text">
            <IconClock size={14} />
            {updatedAt
              ? `Updated ${updatedAt.toLocaleTimeString()}`
              : 'Loading status…'}
          </span>
          <button
            type="button"
            className="v2-btn"
            onClick={refresh}
            disabled={refreshing}
          >
            <IconRefresh />
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      <div className="v2-ov-tiles">
        <StatCard
          label="Apps healthy"
          value={`${healthy}/${apps.length}`}
          sub={
            attention.length ? `${attention.length} need attention` : 'All good'
          }
          tone={appsTone(healthLoaded, redCount, attention.length)}
          icon={<IconActivity size={22} />}
          series={agg.map((x) => x.healthy)}
          domain={seriesDomain(
            'ratio',
            agg.map((x) => x.healthy),
          )}
          trendLabel={trendOf('Apps healthy')}
          loading={!healthLoaded}
        />
        <StatCard
          label="Pods running"
          value={
            snapshot ? `${snapshot.pods.running}/${snapshot.pods.total}` : ''
          }
          sub={
            snapshot
              ? `${snapshot.pods.pending} pending · ${snapshot.pods.failed} failed`
              : ''
          }
          tone={podsTone(snapshot?.pods ?? { pending: 0, failed: 0 })}
          icon={<IconBox size={22} />}
          series={agg.map((x) => x.pods)}
          domain={seriesDomain(
            'ratio',
            agg.map((x) => x.pods),
          )}
          trendLabel={trendOf('Pods ready across apps')}
          loading={!snapshot && !snapshotError}
        />
        <StatCard
          label="Needs attention"
          value={String(attention.length)}
          sub={attention.length ? 'See below' : 'Nothing failing'}
          tone={attentionTone(healthLoaded, redCount, attention.length)}
          icon={<IconAlertTriangle size={22} />}
          series={agg.map((x) => x.attention)}
          domain={seriesDomain(
            'count',
            agg.map((x) => x.attention),
          )}
          trendLabel={trendOf('Apps needing attention')}
          loading={!healthLoaded}
        />
        <StatCard
          label="Nodes"
          value={snapshot ? String(snapshot.nodeCount) : ''}
          tone="blue"
          icon={<IconServer size={22} />}
          loading={!snapshot && !snapshotError}
        />
      </div>
      {snapshotError && <div className="error-message">{snapshotError}</div>}

      {attention.length > 0 && health && (
        <section className="v2-ov-section" aria-label="Needs attention">
          <h2>Needs attention</h2>
          <ul className="v2-ov-attention">
            {attention.map((app) => {
              const h = health[app.name]
              return (
                <li key={app.name} className={`v2-ov-attention-${h.level}`}>
                  <StatusPill level={h.level} />
                  <span className="v2-ov-attention-name">
                    {appDisplayName(app.name, app.app_name)}
                  </span>
                  <span className="v2-ov-attention-info">
                    {appHealthDetail(h)}
                  </span>
                  {assistantEnabled && (
                    <button
                      type="button"
                      className="v2-btn v2-btn-sm"
                      aria-label={`Ask the assistant about ${app.name}`}
                      onClick={() =>
                        askAssistant(
                          buildAttentionQuestion({
                            title: appDisplayName(app.name, app.app_name),
                            detail: appHealthDetail(h),
                            severity: h.level === 'red' ? 'red' : 'yellow',
                            source: 'app',
                          }),
                        )
                      }
                    >
                      Ask Assistant
                    </button>
                  )}
                  <Link to={appPath(app)} className="v2-btn v2-btn-sm">
                    View
                    <IconArrowUpRight size={14} />
                  </Link>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      <section className="v2-ov-section" aria-label="Apps">
        <h2>Apps</h2>
        {!appsLoaded ? (
          <div className="v2-ov-apps" role="status" aria-label="Loading apps">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div className="v2-ov-app v2-ov-app-skel" key={i}>
                <Skeleton w={36} h={36} radius={8} spinner={i === 0} />
                <Skeleton w="60%" h={14} />
                <Skeleton w="40%" h={12} />
              </div>
            ))}
          </div>
        ) : apps.length === 0 ? (
          <div className="empty-state">
            <p>No installed apps with a UI yet.</p>
          </div>
        ) : (
          <div className="v2-ov-apps">
            {sortedApps.map((app) => (
              <AppCard
                key={app.name}
                app={app}
                health={health?.[app.name]}
                vaultwardenUrl={vaultwardenUrl}
                compact
              />
            ))}
          </div>
        )}
      </section>

      <section className="v2-ov-section" aria-label="Nodes">
        <h2>Nodes</h2>
        {!snapshot ? (
          <div className="v2-ov-nodes">
            <Skeleton w="100%" h={96} radius={10} />
          </div>
        ) : snapshot.nodes.length === 0 ? (
          <div className="empty-state">
            <p>No node resource data available.</p>
          </div>
        ) : (
          <div className="v2-ov-nodes">
            {snapshot.nodes.map((n) => (
              <div className="v2-ov-node" key={n.name ?? 'node'}>
                <h3>{n.name || '—'}</h3>
                <Bar
                  label="CPU allocatable"
                  used={num(n.cpu?.allocatable)}
                  total={num(n.cpu?.capacity)}
                  fmt={formatCpu}
                />
                <Bar
                  label="Memory allocatable"
                  used={num(n.memory?.allocatable)}
                  total={num(n.memory?.capacity)}
                  fmt={formatBytes}
                />
              </div>
            ))}
          </div>
        )}
      </section>

      {snapshot && (
        <section className="v2-ov-section" aria-label="Infrastructure">
          <h2>Infrastructure</h2>
          <div className="v2-ov-infra">
            {INFRA_GROUPS.map((g) => {
              const c = snapshot.infra.find((x) => x.name === g.componentName)
              return (
                <div className="v2-ov-infra-item" key={g.title}>
                  <div>
                    <div className="v2-ov-infra-title">{g.title}</div>
                    <div className="v2-ov-infra-name">{g.componentName}</div>
                  </div>
                  <span className={`v2-status v2-status-${infraLevel(c)}`}>
                    <span className="v2-status-dot" />
                    {infraLabel(c)}
                  </span>
                  {c?.message && (
                    <div className="v2-ov-infra-msg">{c.message}</div>
                  )}
                </div>
              )
            })}
          </div>
        </section>
      )}
    </div>
  )
}
