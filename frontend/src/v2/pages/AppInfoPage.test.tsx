import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import AppInfoPage from './AppInfoPage'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import { ConfirmProvider } from '@/components/ConfirmDialog/ConfirmDialog'
import { CatalogDataContext } from '@/contexts/CatalogDataContext'

const api = vi.hoisted(() => ({
  info: vi.fn(),
  vars: vi.fn(),
  route: vi.fn(),
  status: vi.fn(),
  logs: vi.fn(),
  diagnosis: vi.fn(),
  assistant: { enabled: false, ask: vi.fn() },
  setCreds: vi.fn(),
  admin: { value: true },
  restart: vi.fn(),
  uninstall: vi.fn(),
  volumes: vi.fn(),
  dbInfo: vi.fn(),
  dbStatus: vi.fn(),
  series: vi.fn(),
  history: vi.fn(),
}))

vi.mock('@/services/api', () => ({
  getCommonBsComponentDeploymentInfo: api.info,
  getCommonBsComponentVariables: api.vars,
  ensureServiceHttpRoute: api.route,
  getCommonBsComponentStatus: api.status,
  getCommonBsPodLogs: api.logs,
  getCommonBsPodDiagnosis: api.diagnosis,
  getDatabasePodDiagnosis: vi.fn(),
  getComponentPodDiagnosis: api.diagnosis,
  getGatewayPodDiagnosis: vi.fn(),
  setCommonBsCredentialsUrl: api.setCreds,
  setDatabaseCredentialsUrl: vi.fn(),
  setComponentCredentialsUrl: vi.fn(),
  setGatewayCredentialsUrl: vi.fn(),
  getDatabasePodLogs: vi.fn(),
  getComponentPodLogs: vi.fn(),
  getGatewayPodLogs: vi.fn(),
  getDatabaseStatus: api.dbStatus,
  getComponentStatus: api.status,
  getGatewayComponentStatus: vi.fn(),
  getDatabaseDeploymentInfo: api.dbInfo,
  getDatabaseVariables: vi.fn(),
  ensureDatabaseHttpRoute: vi.fn(),
  getComponentDeploymentInfo: api.info,
  getComponentVariables: vi.fn(),
  ensureComponentHttpRoute: vi.fn(),
  getGatewayComponentDeploymentInfo: vi.fn(),
  getGatewayComponentVariables: vi.fn(),
  ensureGatewayHttpRoute: vi.fn(),
  restartCommonBsComponent: api.restart,
  restartComponent: vi.fn(),
  restartGatewayComponent: vi.fn(),
  uninstallCommonBsComponent: api.uninstall,
  getAppVolumes: api.volumes,
  deleteVolume: vi.fn(),
  uninstallDatabase: vi.fn(),
  uninstallComponent: vi.fn(),
  uninstallGatewayComponent: vi.fn(),
  getPodSeries: api.series,
  getAppHistory: api.history,
}))
vi.mock('@/contexts/AssistantContext', () => ({
  useAssistant: () => ({
    enabled: api.assistant.enabled,
    askAssistant: api.assistant.ask,
  }),
}))
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: api.admin.value }),
}))
vi.mock('@/pages/Categories/Mcp/McpEntryDetail', () => ({
  default: () => null,
}))

const renderPage = () =>
  render(
    <ConfirmProvider>
      <MemoryRouter initialEntries={['/services/openwebui']}>
        <Routes>
          <Route
            path="services/:componentName"
            element={<AppInfoPage kind="services" />}
          />
        </Routes>
      </MemoryRouter>
    </ConfirmProvider>,
  )

describe('AppInfoPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.status.mockResolvedValue(null)
    api.volumes.mockResolvedValue({
      app: 'openwebui',
      release: 'openwebui',
      namespace: 'apps',
      volumes: [],
    })
    api.series.mockResolvedValue({ available: false, pods: [] })
    api.history.mockResolvedValue({ app_name: 'openwebui', events: [] })
    api.admin.value = true
    api.assistant.enabled = false
  })

  it('does not resolve the route on load; opens a new tab on click', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockResolvedValue({ name: 'openwebui', has_ui: true })
    api.route.mockResolvedValue({ url: 'https://app.example.com/' })
    const tab = { location: { href: '' }, opener: {}, close: vi.fn() }
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as never)
    renderPage()
    const btn = await screen.findByRole('button', { name: /open app/i })
    expect(api.route).not.toHaveBeenCalled()
    expect(document.querySelector('iframe')).toBeNull()
    fireEvent.click(btn)
    await waitFor(() =>
      expect(tab.location.href).toBe('http://app.example.com/'),
    )
    expect(open).toHaveBeenCalledWith('', '_blank')
    expect(tab.opener).toBeNull()
  })

  it('keeps the info view when the route call fails', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockResolvedValue({ name: 'openwebui', has_ui: true })
    api.route.mockRejectedValue(
      new Error('Request failed with status code 503'),
    )
    const tab = { location: { href: '' }, opener: {}, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(tab as never)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /open app/i }))
    expect(await screen.findByText(/503/)).toBeInTheDocument()
    expect(tab.close).toHaveBeenCalled()
    expect(
      screen.getByText('Ready', { selector: '.v2-status' }),
    ).toBeInTheDocument()
  })

  it('shows a green status pill and the catalog logo', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockResolvedValue({
      name: 'openwebui',
      has_ui: true,
      logo: 'logos/x.png',
      description: 'Chat UI',
    })
    renderPage()
    const pill = await screen.findByText('Ready', { selector: '.v2-status' })
    expect(pill.className).toContain('v2-status-green')
    expect(await screen.findByText('Chat UI')).toBeInTheDocument()
    await waitFor(() =>
      expect(document.querySelector('img')?.getAttribute('src')).toBe(
        '/api/common-bs/components/openwebui/logo',
      ),
    )
  })

  it('reads this app only: one status call, no catalog list', async () => {
    api.info.mockResolvedValue({
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockResolvedValue({
      name: 'openwebui',
      has_ui: true,
      app_name: 'Open WebUI',
      version: '1.2.3',
      category: 'chat',
    })
    renderPage()
    expect(await screen.findByText('1.2.3')).toBeTruthy()
    expect(screen.getByText('chat')).toBeTruthy()
    expect(api.status).toHaveBeenCalledTimes(1)
    expect(api.status).toHaveBeenCalledWith('openwebui')
  })

  it('shows red when a pod is crash looping', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'CrashLoopBackOff', ready: '0/1' }],
    })
    renderPage()
    const pill = await screen.findByText('Failing')
    expect(pill.className).toContain('v2-status-red')
  })

  it('shows yellow when a running pod is only partly ready', async () => {
    api.info.mockResolvedValue({
      pods: [
        { name: 'a', status: 'Running', ready: '1/1' },
        { name: 'b', status: 'Running', ready: '1/2' },
      ],
    })
    renderPage()
    const pill = await screen.findByText('Starting')
    expect(pill.className).toContain('v2-status-yellow')
  })

  it('ignores finished Job pods when deciding it is ready', async () => {
    api.info.mockResolvedValue({
      pods: [
        { name: 'a', status: 'Running', ready: '2/2' },
        { name: 'job', status: 'Succeeded', ready: '0/1' },
      ],
    })
    renderPage()
    const pill = await screen.findByText('Ready', { selector: '.v2-status' })
    expect(pill.className).toContain('v2-status-green')
  })

  it('shows a skeleton card while status loads, then the real card', async () => {
    let resolveInfo!: (v: unknown) => void
    api.info.mockReturnValue(new Promise((r) => (resolveInfo = r)))
    renderPage()
    const loading = screen.getByRole('status', { name: /loading openwebui/i })
    expect(loading.querySelectorAll('.v2-skeleton').length).toBeGreaterThan(3)
    expect(
      loading.querySelectorAll('.v2-spinner').length,
    ).toBeGreaterThanOrEqual(3)
    expect(
      screen.getByRole('heading', { name: 'openwebui' }),
    ).toBeInTheDocument()
    resolveInfo({ pods: [{ name: 'p', status: 'Running', ready: '1/1' }] })
    expect(
      await screen.findByText('Ready', { selector: '.v2-status' }),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: /loading openwebui/i }),
    ).toBeNull()
  })

  it('shows Version/Category placeholders until the catalog info arrives', async () => {
    api.info.mockResolvedValue({
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    let resolveList!: (v: unknown) => void
    api.status.mockReturnValue(new Promise((r) => (resolveList = r)))
    renderPage()
    await screen.findByText('apps')
    const version = screen.getByText('Version').parentElement!
    const category = screen.getByText('Category').parentElement!
    expect(version.querySelector('.v2-skeleton')).not.toBeNull()
    expect(category.querySelector('.v2-skeleton')).not.toBeNull()
    resolveList({ name: 'openwebui', version: '0.1.0', category: 'custom' })
    expect(await screen.findByText('0.1.0')).toBeInTheDocument()
    expect(screen.getByText('custom')).toBeInTheDocument()
    expect(version.querySelector('.v2-skeleton')).toBeNull()
  })

  it('drops the placeholders if the catalog request fails', async () => {
    api.info.mockResolvedValue({
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockRejectedValue(new Error('boom'))
    renderPage()
    await screen.findByText('apps')
    await waitFor(() => expect(screen.queryByText('Version')).toBeNull())
  })

  it('keeps a button placeholder until the status call returns has_ui', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    let resolveStatus!: (v: unknown) => void
    api.status.mockReturnValue(new Promise((r) => (resolveStatus = r)))
    renderPage()
    await screen.findByText('Ready', { selector: '.v2-status' })
    expect(screen.queryByRole('button', { name: /open app/i })).toBeNull()
    expect(
      document.querySelectorAll('.v2-app-info-actions .v2-skeleton').length,
    ).toBe(1)
    resolveStatus({ name: 'openwebui', has_ui: true })
    expect(
      await screen.findByRole('button', { name: /open app/i }),
    ).toBeInTheDocument()
  })

  it('opens a live log window for a pod from its Logs button', async () => {
    api.info.mockResolvedValue({
      namespace: 'apps',
      pods: [{ name: 'app-1', status: 'Running', ready: '1/1' }],
    })
    api.logs.mockResolvedValue({ logs: 'hello from pod', container: 'main' })
    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: /logs for app-1/i }),
    )
    expect(await screen.findByText('hello from pod')).toBeInTheDocument()
    expect(api.logs).toHaveBeenCalledWith('openwebui', 'app-1', 'apps', 300)
    expect(
      screen.getByRole('dialog', { name: /logs for app-1/i }),
    ).toBeInTheDocument()
  })

  it('links to Vaultwarden searching for the app when a vault URL is configured', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    api.status.mockResolvedValue({ name: 'openwebui', app_name: 'Open WebUI' })
    render(
      <ConfirmProvider>
        <FeaturesProvider
          config={{
            backup_enabled: false,
            vaultwarden_url: 'https://vault.example.io',
          }}
        >
          <MemoryRouter initialEntries={['/services/openwebui']}>
            <Routes>
              <Route
                path="services/:componentName"
                element={<AppInfoPage kind="services" />}
              />
            </Routes>
          </MemoryRouter>
        </FeaturesProvider>
      </ConfirmProvider>,
    )
    const link = await screen.findByRole('link', { name: /credentials/i })
    await waitFor(() =>
      expect(link.getAttribute('href')).toBe(
        'https://vault.example.io/#/vault?search=Open%20WebUI',
      ),
    )
    expect(link).toHaveAttribute('target', '_blank')
    expect(link.getAttribute('rel')).toContain('noopener')
  })

  const infoOk = () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
  }

  it('uses a direct credentials link from the catalog instead of searching', async () => {
    infoOk()
    api.status.mockResolvedValue({
      name: 'openwebui',
      credentials_url: 'https://vault.example.io/#/vault?itemId=abc',
      credentials_url_source: 'override',
    })
    renderPage()
    const link = await screen.findByRole('link', { name: /credentials/i })
    await waitFor(() =>
      expect(link.getAttribute('href')).toBe(
        'https://vault.example.io/#/vault?itemId=abc',
      ),
    )
  })

  it('lets an admin save a direct link and updates the button', async () => {
    infoOk()
    api.setCreds.mockResolvedValue({
      credentials_url: 'https://vault.example.io/#/vault?itemId=new',
      credentials_url_source: 'override',
    })
    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: /edit credentials link/i }),
    )
    const input = screen.getByLabelText('Credentials link')
    fireEvent.change(input, {
      target: { value: 'https://vault.example.io/#/vault?itemId=new' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(api.setCreds).toHaveBeenCalledWith(
        'openwebui',
        'https://vault.example.io/#/vault?itemId=new',
      ),
    )
    const link = await screen.findByRole('link', { name: /credentials/i })
    expect(link.getAttribute('href')).toBe(
      'https://vault.example.io/#/vault?itemId=new',
    )
  })

  it('hides the edit button from non-admins', async () => {
    infoOk()
    api.admin.value = false
    renderPage()
    await screen.findByText('Ready', { selector: '.v2-status' })
    expect(
      screen.queryByRole('button', { name: /edit credentials link/i }),
    ).toBeNull()
  })

  it('hides the Credentials link when no vault URL is configured', async () => {
    api.info.mockResolvedValue({
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    })
    renderPage()
    await screen.findByText('Ready', { selector: '.v2-status' })
    expect(screen.queryByRole('link', { name: /credentials/i })).toBeNull()
  })

  it('shows install guidance when not installed', async () => {
    api.info.mockResolvedValue({ pods: [] })
    renderPage()
    expect(await screen.findByText(/not installed/i)).toBeInTheDocument()
    expect(api.route).not.toHaveBeenCalled()
  })

  describe('with the sidebar catalog data already loaded', () => {
    const teamboard = {
      name: 'teamboard',
      app_name: 'TeamBoard',
      description: 'Boards for teams',
      version: '0.1.0',
      category: 'custom',
      namespace: 'apps',
      status: 'installed',
      has_ui: true,
    }
    const renderCategory = () =>
      render(
        <ConfirmProvider>
          <CatalogDataContext.Provider
            value={{
              categories: [{ key: 'custom', title: 'Custom Apps' }],
              componentsWithUI: [teamboard],
              categoriesLoaded: true,
              componentsLoaded: true,
            }}
          >
            <MemoryRouter initialEntries={['/categories/custom/teamboard']}>
              <Routes>
                <Route
                  path="categories/:category/:componentName"
                  element={<AppInfoPage kind="categories" />}
                />
              </Routes>
            </MemoryRouter>
          </CatalogDataContext.Provider>
        </ConfirmProvider>,
      )

    it('draws the card at once and only waits for the pods', async () => {
      api.info.mockReturnValue(new Promise(() => {})) // pods never arrive
      api.status.mockReturnValue(new Promise(() => {})) // nor does status
      renderCategory()
      expect(
        screen.getByRole('heading', { name: 'TeamBoard' }),
      ).toBeInTheDocument()
      expect(screen.getByText('Boards for teams')).toBeInTheDocument()
      expect(screen.getByText('0.1.0')).toBeInTheDocument()
      expect(screen.getByText('custom')).toBeInTheDocument()
      expect(screen.getByText('apps')).toBeInTheDocument()
      expect(
        screen.getByRole('button', { name: /open app/i }),
      ).toBeInTheDocument()
      // only the pods area is still loading; no full-card skeleton
      expect(screen.getByRole('status', { name: /loading pods/i })).toBeTruthy()
      expect(
        screen.queryByRole('status', { name: /loading teamboard/i }),
      ).toBeNull()
    })

    it('fills in the pods when they arrive and makes no variables request', async () => {
      let resolveInfo!: (v: unknown) => void
      api.info.mockReturnValue(new Promise((r) => (resolveInfo = r)))
      api.status.mockResolvedValue({ ...teamboard })
      renderCategory()
      expect(screen.getByRole('status', { name: /loading pods/i })).toBeTruthy()
      resolveInfo({
        namespace: 'apps',
        pods: [{ name: 'teamboard-1', status: 'Running', ready: '1/1' }],
      })
      expect(
        await screen.findByText('Ready', { selector: '.v2-status' }),
      ).toBeInTheDocument()
      expect(screen.getByText('teamboard-1')).toBeInTheDocument()
      expect(screen.queryByRole('status', { name: /loading pods/i })).toBeNull()
      expect(api.vars).not.toHaveBeenCalled()
    })

    it('keeps the card when the status call fails', async () => {
      api.info.mockResolvedValue({
        namespace: 'apps',
        pods: [{ name: 'teamboard-1', status: 'Running', ready: '1/1' }],
      })
      api.status.mockRejectedValue(new Error('boom'))
      renderCategory()
      expect(
        await screen.findByText('Ready', { selector: '.v2-status' }),
      ).toBeInTheDocument()
      expect(
        screen.getByRole('heading', { name: 'TeamBoard' }),
      ).toBeInTheDocument()
      expect(screen.getByText('0.1.0')).toBeInTheDocument()
    })

    it('adds the credentials link when status returns, on top of the shown card', async () => {
      api.info.mockResolvedValue({
        pods: [{ name: 'teamboard-1', status: 'Running', ready: '1/1' }],
      })
      api.status.mockResolvedValue({
        ...teamboard,
        credentials_url: 'https://vault.example.io/#/vault?itemId=tb',
        credentials_url_source: 'override',
      })
      renderCategory()
      const link = await screen.findByRole('link', { name: /credentials/i })
      await waitFor(() =>
        expect(link.getAttribute('href')).toBe(
          'https://vault.example.io/#/vault?itemId=tb',
        ),
      )
    })

    it('hides Uninstall when the app is not installed, shows it for a stuck install', async () => {
      api.info.mockResolvedValue({ namespace: 'apps', pods: [] })
      api.status.mockResolvedValue({ ...teamboard, status: 'available' })
      const { unmount } = renderCategory()
      await screen.findByText(/not installed or no pods found/i)
      expect(screen.queryByRole('button', { name: /uninstall/i })).toBeNull()
      unmount()
      api.status.mockResolvedValue({ ...teamboard, status: 'installing' })
      renderCategory()
      await screen.findByText(/not installed or no pods found/i)
      expect(
        await screen.findByRole('button', { name: /uninstall/i }),
      ).toBeTruthy()
    })

    it('replaces the card with the not-installed message when there are no pods', async () => {
      api.info.mockResolvedValue({ namespace: 'apps', pods: [] })
      api.status.mockResolvedValue({ ...teamboard })
      renderCategory()
      expect(
        await screen.findByText(/not installed or no pods found/i),
      ).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /open app/i })).toBeNull()
    })

    it('explains a stuck pod from its Why? button', async () => {
      api.info.mockResolvedValue({
        namespace: 'apps',
        pods: [
          {
            name: 'teamboard-2',
            status: 'Pending',
            ready: '0/1',
            reason: 'ImagePullBackOff',
            namespace: 'apps',
          },
        ],
      })
      api.status.mockResolvedValue({ ...teamboard })
      api.diagnosis.mockResolvedValue({
        pod: 'teamboard-2',
        namespace: 'apps',
        headline: "Can't pull the image",
        hint: 'Check that the tag exists.',
        detail: 'not found',
        containers: [],
        conditions: [],
        events: [],
      })
      renderCategory()
      expect(await screen.findByText('ImagePullBackOff')).toBeInTheDocument()
      fireEvent.click(
        await screen.findByRole('button', {
          name: /why is teamboard-2 not ready/i,
        }),
      )
      expect(
        await screen.findByText("Can't pull the image"),
      ).toBeInTheDocument()
      expect(api.diagnosis).toHaveBeenCalledWith(
        'teamboard',
        'teamboard-2',
        'apps',
      )
      fireEvent.click(screen.getByRole('button', { name: /close/i }))
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    })

    describe('Ask Assistant', () => {
      const stuck = () => {
        api.info.mockResolvedValue({
          namespace: 'apps',
          pods: [
            {
              name: 'teamboard-2',
              status: 'Pending',
              ready: '0/1',
              reason: 'ImagePullBackOff',
              namespace: 'apps',
            },
          ],
        })
        api.status.mockResolvedValue({ ...teamboard })
        api.diagnosis.mockResolvedValue({
          pod: 'teamboard-2',
          namespace: 'apps',
          phase: 'Pending',
          headline: "Can't pull the image",
          hint: 'Check that the tag exists.',
          detail: 'not found',
          reason: 'ImagePullBackOff',
          containers: [],
          conditions: [],
          events: [],
        })
      }
      const openWhy = async () => {
        renderCategory()
        fireEvent.click(
          await screen.findByRole('button', {
            name: /why is teamboard-2 not ready/i,
          }),
        )
        await screen.findByText("Can't pull the image")
      }

      it('asks the assistant about this pod and closes the panel', async () => {
        stuck()
        api.assistant.enabled = true
        await openWhy()
        fireEvent.click(screen.getByRole('button', { name: /ask assistant/i }))
        expect(api.assistant.ask).toHaveBeenCalledTimes(1)
        const question = api.assistant.ask.mock.calls[0][0] as string
        expect(question).toContain('teamboard-2')
        expect(question).toContain('TeamBoard')
        expect(question).toContain('ImagePullBackOff')
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
      })

      it('asks straight from the pod row with the full diagnosis', async () => {
        stuck()
        api.assistant.enabled = true
        renderCategory()
        fireEvent.click(
          await screen.findByRole('button', {
            name: /ask the assistant about teamboard-2/i,
          }),
        )
        await waitFor(() => expect(api.assistant.ask).toHaveBeenCalledTimes(1))
        expect(api.diagnosis).toHaveBeenCalledWith(
          'teamboard',
          'teamboard-2',
          'apps',
        )
        const question = api.assistant.ask.mock.calls[0][0] as string
        expect(question).toContain("Can't pull the image") // from the diagnosis
        expect(question).toContain('TeamBoard')
      })

      it('falls back to a short question when the diagnosis cannot be read', async () => {
        stuck()
        api.diagnosis.mockRejectedValue(new Error('boom'))
        api.assistant.enabled = true
        renderCategory()
        fireEvent.click(
          await screen.findByRole('button', {
            name: /ask the assistant about teamboard-2/i,
          }),
        )
        await waitFor(() => expect(api.assistant.ask).toHaveBeenCalledTimes(1))
        const question = api.assistant.ask.mock.calls[0][0] as string
        expect(question).toContain('teamboard-2')
        expect(question).toContain('ImagePullBackOff')
        expect(question).not.toContain('What the platform found')
      })

      it('has no Ask button on the row when the assistant is off', async () => {
        stuck()
        renderCategory()
        await screen.findByRole('button', {
          name: /why is teamboard-2 not ready/i,
        })
        expect(
          screen.queryByRole('button', { name: /ask the assistant about/i }),
        ).toBeNull()
      })

      it('is not offered when the assistant is off', async () => {
        stuck()
        await openWhy()
        expect(
          screen.queryByRole('button', { name: /ask assistant/i }),
        ).toBeNull()
      })
    })
  })
  describe('restart', () => {
    const pods = {
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    }

    it('lets an admin restart after confirming, then refetches pods', async () => {
      api.info.mockResolvedValue(pods)
      api.restart.mockResolvedValue({})
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /restart/i }))
      expect(api.restart).not.toHaveBeenCalled() // confirm required
      const calls = api.info.mock.calls.length
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Restart',
        }),
      )
      await waitFor(() => expect(api.restart).toHaveBeenCalledWith('openwebui'))
      expect(await screen.findByText(/restart requested/i)).toBeTruthy()
      expect(api.info.mock.calls.length).toBeGreaterThan(calls)
    })

    it('does nothing when the confirm is cancelled', async () => {
      api.info.mockResolvedValue(pods)
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /restart/i }))
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Cancel',
        }),
      )
      expect(api.restart).not.toHaveBeenCalled()
    })

    it('shows an error when the restart fails', async () => {
      api.info.mockResolvedValue(pods)
      api.restart.mockRejectedValue(new Error('boom'))
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /restart/i }))
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Restart',
        }),
      )
      expect(await screen.findByText(/boom/)).toBeTruthy()
    })

    it('hides Restart from viewers', async () => {
      api.admin.value = false
      api.info.mockResolvedValue(pods)
      renderPage()
      await screen.findByText('Ready', { selector: '.v2-status' })
      expect(screen.queryByRole('button', { name: /restart/i })).toBeNull()
    })

    it('hides Restart for databases (no backend route)', async () => {
      api.dbInfo.mockResolvedValue(pods)
      api.dbStatus.mockResolvedValue(null)
      render(
        <ConfirmProvider>
          <MemoryRouter initialEntries={['/databases/pg']}>
            <Routes>
              <Route
                path="databases/:componentName"
                element={<AppInfoPage kind="databases" />}
              />
            </Routes>
          </MemoryRouter>
        </ConfirmProvider>,
      )
      await screen.findByText('Ready', { selector: '.v2-status' })
      expect(screen.queryByRole('button', { name: /restart/i })).toBeNull()
    })
  })

  describe('uninstall', () => {
    const pods = {
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    }

    it('lets an admin uninstall only after confirming', async () => {
      api.info.mockResolvedValue(pods)
      api.uninstall.mockResolvedValue({})
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /uninstall/i }))
      expect(api.uninstall).not.toHaveBeenCalled()
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Uninstall',
        }),
      )
      await waitFor(() =>
        expect(api.uninstall).toHaveBeenCalledWith('openwebui'),
      )
      expect(await screen.findByText(/uninstall requested/i)).toBeTruthy()
    })

    it('does nothing when the confirm is cancelled', async () => {
      api.info.mockResolvedValue(pods)
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /uninstall/i }))
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Cancel',
        }),
      )
      expect(api.uninstall).not.toHaveBeenCalled()
    })

    it('shows an error when the uninstall fails', async () => {
      api.info.mockResolvedValue(pods)
      api.uninstall.mockRejectedValue(new Error('helm failed'))
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: /uninstall/i }))
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Uninstall',
        }),
      )
      expect(await screen.findByText(/helm failed/)).toBeTruthy()
    })

    it('hides Uninstall from viewers', async () => {
      api.admin.value = false
      api.info.mockResolvedValue(pods)
      renderPage()
      await screen.findByText('Ready', { selector: '.v2-status' })
      expect(screen.queryByRole('button', { name: /uninstall/i })).toBeNull()
    })
  })

  describe('resources card', () => {
    const pods = {
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    }

    it('shows a quiet note when monitoring is not available', async () => {
      api.info.mockResolvedValue(pods)
      renderPage()
      expect(
        await screen.findByText(/install monitoring to see resource usage/i),
      ).toBeTruthy()
      expect(document.querySelector('.error-message')).toBeNull()
    })

    it('colours the curve by share of the limit and shows req/limit', async () => {
      api.info.mockResolvedValue(pods)
      api.series.mockResolvedValue({
        available: true,
        pods: [
          {
            pod: 'p',
            cpu: [
              [1, 0.1],
              [2, 0.95],
            ],
            mem: [
              [1, 100 * 1024 ** 2],
              [2, 100 * 1024 ** 2],
            ],
            cpu_request: 0.5,
            cpu_limit: 1,
            mem_request: 128 * 1024 ** 2,
            mem_limit: 512 * 1024 ** 2,
          },
        ],
      })
      renderPage()
      const cpu = await screen.findByRole('img', { name: /cpu usage/i })
      expect(cpu.getAttribute('class')).toContain('v2-spark-red')
      const mem = screen.getByRole('img', { name: /memory usage/i })
      expect(mem.getAttribute('class')).toContain('v2-spark-green')
      expect(screen.getByText('500m/1.00')).toBeTruthy()
      expect(screen.getByText('128Mi/512Mi')).toBeTruthy()
      expect(api.series).toHaveBeenCalledWith('apps', ['p'], 30)
    })

    it('renders nothing and calls no series endpoint for viewers', async () => {
      api.admin.value = false
      api.info.mockResolvedValue(pods)
      renderPage()
      await screen.findByText('Ready', { selector: '.v2-status' })
      expect(screen.queryByLabelText('Resources')).toBeNull()
      expect(api.series).not.toHaveBeenCalled()
    })
  })

  describe('history card', () => {
    const pods = {
      namespace: 'apps',
      pods: [{ name: 'p', status: 'Running', ready: '1/1' }],
    }
    const ev = (over: Record<string, unknown>) => ({
      id: 1,
      app_name: 'openwebui',
      kind: 'services',
      action: 'restart',
      actor: 'alice',
      actor_role: 'admin',
      via: 'ui',
      image_repo: null,
      image_tag: null,
      chart_version: null,
      created_at: '2026-01-01T10:00:00',
      ...over,
    })

    it('renders rows with badges, via tag and version', async () => {
      api.info.mockResolvedValue(pods)
      api.history.mockResolvedValue({
        app_name: 'openwebui',
        events: [
          ev({ id: 3, action: 'upgrade', image_tag: 'v2', via: 'assistant' }),
          ev({ id: 2, action: 'uninstall', chart_version: '1.2.3' }),
          ev({ id: 1, action: 'restart' }),
        ],
      })
      renderPage()
      const card = await screen.findByRole('region', { name: 'History' })
      await within(card).findByText('upgrade')
      expect(within(card).getByText('upgrade').className).toMatch(/blue/)
      expect(within(card).getByText('uninstall').className).toMatch(/red/)
      expect(within(card).getByText('restart').className).toMatch(/neutral/)
      expect(within(card).getByText(/via assistant/)).toBeTruthy()
      expect(within(card).getByText('v2')).toBeTruthy()
      expect(within(card).getByText('1.2.3')).toBeTruthy()
      expect(api.history).toHaveBeenCalledWith('openwebui', 50)
    })

    it('shows the empty state', async () => {
      api.info.mockResolvedValue(pods)
      renderPage()
      expect(await screen.findByText(/no recorded changes yet/i)).toBeTruthy()
    })

    it('does not fetch or mount for viewers', async () => {
      api.admin.value = false
      api.info.mockResolvedValue(pods)
      renderPage()
      await screen.findByText('Ready', { selector: '.v2-status' })
      expect(api.history).not.toHaveBeenCalled()
      expect(screen.queryByRole('region', { name: 'History' })).toBeNull()
    })

    it('refetches after a successful restart', async () => {
      api.info.mockResolvedValue(pods)
      api.restart.mockResolvedValue({})
      renderPage()
      await screen.findByText(/no recorded changes yet/i)
      const calls = api.history.mock.calls.length
      fireEvent.click(await screen.findByRole('button', { name: /restart/i }))
      fireEvent.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Restart',
        }),
      )
      await waitFor(() =>
        expect(api.history.mock.calls.length).toBeGreaterThan(calls),
      )
    })
  })
})
