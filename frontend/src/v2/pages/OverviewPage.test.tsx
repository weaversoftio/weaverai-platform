import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import OverviewPage from './OverviewPage'
import { filterInstalled } from '../installedApps'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import { recordHealth, resetHealthHistory } from '../healthHistory'

const api = vi.hoisted(() => ({
  snapshot: vi.fn(),
  health: vi.fn(),
  apps: vi.fn(),
  assistant: { enabled: false, ask: vi.fn() },
}))

vi.mock('@/contexts/AssistantContext', () => ({
  useAssistant: () => ({
    enabled: api.assistant.enabled,
    askAssistant: api.assistant.ask,
  }),
}))

vi.mock('@/services/api', () => ({
  getClusterOverviewSnapshot: api.snapshot,
  getComponentsHealth: api.health,
  getComponentsWithUI: api.apps,
}))
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: true }),
}))

const snapshot = {
  metrics: {
    node_count: 2,
    pod_counts: { total: 40, running: 36, pending: 3, failed: 1, succeeded: 0 },
  },
  node_resources: [
    {
      name: 'k8s-sn',
      cpu: { capacity: 16, allocatable: 12 },
      memory: { capacity: 2 ** 34, allocatable: 2 ** 33 },
    },
  ],
  infrastructure_components: [
    { name: 'mayastor', installed: true, status: 'green', message: 'ok' },
  ],
}

const app = (name: string, extra = {}) => ({
  name,
  app_name: name.toUpperCase(),
  category: 'chat',
  status: 'installed',
  ...extra,
})

const h = (level: string, ready: number, total: number, failing = 0) => ({
  ready,
  total,
  failing,
  level,
  namespace: 'apps',
})

const renderPage = (vault = '') =>
  render(
    <FeaturesProvider
      config={{ backup_enabled: false, vaultwarden_url: vault }}
    >
      <MemoryRouter>
        <OverviewPage />
      </MemoryRouter>
    </FeaturesProvider>,
  )

describe('OverviewPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    localStorage.clear()
    resetHealthHistory()
    api.snapshot.mockResolvedValue(snapshot)
    api.assistant.enabled = false
  })

  it('filters to installed apps only', () => {
    const out = filterInstalled([
      app('a'),
      app('b', { status: 'available' }),
      app('c', { status: 'available', installation_state: 'completed' }),
    ] as never)
    expect(out.map((c) => c.name)).toEqual(['a', 'c'])
  })

  it('shows tiles, app cards with health, and the attention strip', async () => {
    api.apps.mockResolvedValue([app('good'), app('crashy'), app('slow')])
    api.health.mockResolvedValue({
      good: h('green', 2, 2),
      crashy: h('red', 1, 2, 1),
      slow: h('yellow', 0, 1),
    })
    renderPage()
    expect(await screen.findByText('1/3')).toBeInTheDocument() // apps healthy
    expect(screen.getByText('36/40')).toBeInTheDocument() // pods running
    expect(screen.getByText('2 need attention')).toBeInTheDocument()

    const strip = screen.getByRole('region', { name: 'Needs attention' })
    expect(within(strip).getByText('CRASHY')).toBeInTheDocument()
    expect(within(strip).getByText('SLOW')).toBeInTheDocument()
    expect(within(strip).queryByText('GOOD')).toBeNull()

    const apps = screen.getByRole('region', { name: 'Apps' })
    const names = within(apps)
      .getAllByRole('heading', { level: 3 })
      .map((n) => n.textContent)
    expect(names).toEqual(['CRASHY', 'SLOW', 'GOOD']) // problems first
    expect(within(apps).getByText('2/2 pods')).toBeInTheDocument()
    expect(
      within(apps).getByRole('link', { name: /open crashy details/i }),
    ).toHaveAttribute('href', '/categories/chat/crashy')
    expect(
      within(apps).getByRole('link', { name: /manage crashy/i }),
    ).toHaveAttribute('href', '/categories/chat/crashy/app')
  })

  it('renders cached apps immediately while the fresh list is still loading', async () => {
    localStorage.setItem(
      'waip_sidebar_cache:componentsWithUI',
      JSON.stringify([app('cached')]),
    )
    api.apps.mockReturnValue(new Promise(() => {})) // never resolves
    api.health.mockResolvedValue({ cached: h('green', 1, 1) })
    renderPage()
    expect(
      await screen.findByRole('heading', { name: 'CACHED', level: 3 }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: /loading apps/i })).toBeNull()
  })

  it('shows skeleton cards while apps load for the first time', () => {
    api.apps.mockReturnValue(new Promise(() => {}))
    renderPage()
    const loading = screen.getByRole('status', { name: /loading apps/i })
    expect(loading.querySelectorAll('.v2-skeleton').length).toBeGreaterThan(5)
  })

  it('does not call the health endpoint when there are no apps and shows an empty state', async () => {
    api.apps.mockResolvedValue([])
    renderPage()
    expect(await screen.findByText(/no installed apps/i)).toBeInTheDocument()
    expect(api.health).not.toHaveBeenCalled()
  })

  it('links Credentials to a direct link, else a vault search', async () => {
    api.apps.mockResolvedValue([
      app('direct', {
        credentials_url: 'https://v.example.io/#/vault?itemId=1',
      }),
      app('plain'),
    ])
    api.health.mockResolvedValue({
      direct: h('green', 1, 1),
      plain: h('green', 1, 1),
    })
    renderPage('https://v.example.io')
    const direct = await screen.findByRole('link', {
      name: /credentials for direct/i,
    })
    expect(direct).toHaveAttribute(
      'href',
      'https://v.example.io/#/vault?itemId=1',
    )
    expect(
      screen.getByRole('link', { name: /credentials for plain/i }),
    ).toHaveAttribute('href', 'https://v.example.io/#/vault?search=PLAIN')
  })

  it('hides Credentials when no vault is configured and no direct link exists', async () => {
    api.apps.mockResolvedValue([app('plain')])
    api.health.mockResolvedValue({ plain: h('green', 1, 1) })
    renderPage('')
    await screen.findByRole('heading', { name: 'PLAIN', level: 3 })
    expect(screen.queryByRole('link', { name: /credentials for/i })).toBeNull()
  })

  it('shows node bars and infrastructure status', async () => {
    api.apps.mockResolvedValue([])
    renderPage()
    expect(await screen.findByText('k8s-sn')).toBeInTheDocument()
    expect(screen.getByText('12 cores / 16 cores')).toBeInTheDocument()
    expect(screen.getByText('Storage')).toBeInTheDocument()
    expect(screen.getByText('Healthy')).toBeInTheDocument()
    expect(screen.getAllByText('Not installed').length).toBe(2) // gateway + load balancer
  })

  it('surfaces a cluster error without hiding the apps', async () => {
    api.snapshot.mockRejectedValue({ response: { status: 404 } })
    api.apps.mockResolvedValue([app('x')])
    api.health.mockResolvedValue({ x: h('green', 1, 1) })
    renderPage()
    expect(await screen.findByText('No cluster connected')).toBeInTheDocument()
    await waitFor(() =>
      expect(
        screen.getByRole('heading', { name: 'X', level: 3 }),
      ).toBeInTheDocument(),
    )
  })

  it('adds Ask Assistant to each attention row and shows the reason', async () => {
    api.assistant.enabled = true
    api.apps.mockResolvedValue([app('good'), app('crashy')])
    api.health.mockResolvedValue({
      good: h('green', 2, 2),
      crashy: { ...h('red', 1, 2, 1), reason: 'ImagePullBackOff' },
    })
    renderPage()
    const strip = await screen.findByRole('region', { name: 'Needs attention' })
    expect(
      within(strip).getByText(/1\/2 pods ready · 1 failing · ImagePullBackOff/),
    ).toBeInTheDocument()
    fireEvent.click(
      within(strip).getByRole('button', {
        name: /ask the assistant about crashy/i,
      }),
    )
    expect(api.assistant.ask).toHaveBeenCalledTimes(1)
    const q = api.assistant.ask.mock.calls[0][0] as string
    expect(q).toContain('"CRASHY"')
    expect(q).toContain('ImagePullBackOff')
  })

  it('has no Ask buttons when the assistant is off', async () => {
    api.apps.mockResolvedValue([app('crashy')])
    api.health.mockResolvedValue({ crashy: h('red', 0, 1, 1) })
    renderPage()
    await screen.findByRole('region', { name: 'Needs attention' })
    expect(
      screen.queryByRole('button', { name: /ask the assistant/i }),
    ).toBeNull()
  })

  describe('redesigned header, stat cards and trends', () => {
    const mixed = () => {
      api.apps.mockResolvedValue([app('good'), app('crashy'), app('slow')])
      api.health.mockResolvedValue({
        good: h('green', 2, 2),
        crashy: h('red', 1, 2, 1),
        slow: h('yellow', 0, 1),
      })
    }
    const statCard = (label: string) =>
      screen
        .getAllByText(label)
        .map((el) => el.closest('.v2-stat'))
        .find(Boolean) as HTMLElement

    it('has the new subtitle, an updated time and the refresh button beside it', async () => {
      mixed()
      renderPage()
      expect(
        screen.getByText(
          'Monitor and manage your AI infrastructure, apps, and workloads',
        ),
      ).toBeInTheDocument()
      expect(await screen.findByText(/^Updated /)).toBeInTheDocument()
      expect(
        screen.getByRole('button', { name: /refresh/i }),
      ).toBeInTheDocument()
    })

    it('tints each stat card by its state, not its position', async () => {
      mixed()
      renderPage()
      await screen.findByText('1/3')
      expect(statCard('Apps healthy').className).toContain('v2-stat-red')
      expect(statCard('Needs attention').className).toContain('v2-stat-red')
      // snapshot has failed pods
      expect(statCard('Pods running').className).toContain('v2-stat-red')
      expect(statCard('Nodes').className).toContain('v2-stat-blue')
    })

    it('shows green for Needs attention when nothing is failing', async () => {
      api.apps.mockResolvedValue([app('good')])
      api.health.mockResolvedValue({ good: h('green', 1, 1) })
      renderPage()
      await screen.findByText('1/1')
      expect(statCard('Needs attention').className).toContain('v2-stat-green')
      expect(screen.getByText('Nothing failing')).toBeInTheDocument()
    })

    it('draws real trends from earlier health readings; Nodes has none', async () => {
      mixed()
      const now = Date.now()
      const reading = (crashy: ReturnType<typeof h>) => ({
        good: h('green', 2, 2),
        crashy,
        slow: h('yellow', 0, 1),
      })
      recordHealth(reading(h('green', 2, 2)) as never, now - 300_000)
      recordHealth(reading(h('red', 1, 2, 1)) as never, now - 200_000)
      renderPage()
      await screen.findByText('1/3')
      const apps = screen.getByRole('region', { name: 'Apps' })
      // app cards carry no curve
      expect(apps.querySelector('svg.v2-spark')).toBeNull()
      expect(
        within(statCard('Apps healthy')).getByRole('img', {
          name: /apps healthy/i,
        }),
      ).toBeInTheDocument()
      expect(
        within(statCard('Pods running')).getByRole('img', {
          name: /pods ready across apps/i,
        }),
      ).toBeInTheDocument()
      expect(statCard('Nodes').querySelector('svg.v2-spark')).toBeNull()
    })

    it('hides the stat-card curve while the readings are flat', async () => {
      mixed()
      renderPage()
      await screen.findByText('1/3')
      expect(statCard('Apps healthy').querySelector('svg.v2-spark')).toBeNull()
    })

    it('drops the logo tile on the app cards', async () => {
      mixed()
      renderPage()
      await screen.findByText('1/3')
      const apps = screen.getByRole('region', { name: 'Apps' })
      expect(apps.querySelector('.v2-ov-app-logo')).toBeNull()
    })
  })
})
