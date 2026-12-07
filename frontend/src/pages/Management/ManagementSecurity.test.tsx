import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import ManagementSecurity, {
  POLL_INTERVAL_MS,
  formatRelative,
  parseServerDate,
  severityKey,
  tagFromRef,
} from './ManagementSecurity'
import * as api from '../../services/api'
import type {
  SbomDocumentSummary,
  SbomFixRow,
  SbomScanState,
  SbomScannerStatus,
  SbomSummary,
  SecretRow,
} from '../../services/api'

const h = vi.hoisted(() => ({ confirm: vi.fn() }))

vi.mock('../../services/api', () => ({
  SBOM_BUSY_STATUSES: ['pending', 'generating', 'analyzing'],
  getSbomStatus: vi.fn(),
  getSbomSummary: vi.fn(),
  listSbomDocuments: vi.fn(),
  listSbomFixes: vi.fn(),
  getSbomDocument: vi.fn(),
  exportSbomDocument: vi.fn(),
  deleteSbomDocument: vi.fn(),
  reanalyzeSbomDocument: vi.fn(),
  analyzeAllSbomDocuments: vi.fn(),
  getSbomScanState: vi.fn(),
  runSbomScanNow: vi.fn(),
  uploadSbom: vi.fn(),
  listSbomRegistryImages: vi.fn(),
  scanSbomRegistryImages: vi.fn(),
  importClusterSboms: vi.fn(),
  listSbomSecrets: vi.fn(),
  ignoreSbomSecret: vi.fn(),
  unignoreSbomSecret: vi.fn(),
  uploadSecretReport: vi.fn(),
  scanClusterConfig: vi.fn(),
}))
vi.mock('../../components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => h.confirm,
}))

const mocked = vi.mocked(api)

const MIN = 60_000
/** Naive-UTC backend timestamp `offsetMs` from now. */
const at = (offsetMs: number) =>
  new Date(Date.now() + offsetMs).toISOString().replace(/\.\d+Z$/, '')

const status: SbomScannerStatus = {
  trivy_available: true,
  trivy_version: '0.56.0',
  trivy_operator_installed: true,
  registry_host: 'weaverai-registry.local',
  osv_api_url: 'https://api.osv.dev',
}

const summary: SbomSummary = {
  products: 2,
  components: 812,
  vulnerabilities: {
    critical: 3,
    high: 7,
    medium: 11,
    low: 2,
    unknown: 1,
    total: 24,
  },
  fixable: 19,
  verified_fixes: 15,
  last_analyzed_at: '2026-11-01T10:00:00Z',
  secrets: { critical: 0, high: 2, medium: 1, low: 0, unknown: 0, total: 3 },
}

const scanIdle = (): SbomScanState => ({
  status: 'idle',
  trigger: 'scheduled',
  started_at: at(-14 * MIN),
  finished_at: at(-10 * MIN),
  // A few seconds of slack so rounding lands on 5 h 50 min.
  next_run_at: at((5 * 60 + 50) * MIN + 5000),
  last_result: 'completed',
  interval_hours: 6,
  schedule_enabled: true,
  documents_total: 2,
  documents_done: 2,
  documents_failed: 0,
  new_vulnerabilities: 2,
  new_secrets: 0,
  error: null,
})

const doc = (over: Partial<SbomDocumentSummary> = {}): SbomDocumentSummary => ({
  id: 1,
  source: 'registry',
  product: 'chat-api',
  version: '1.2.0',
  image_ref: 'weaverai-registry.local/chat-api:1.2.0',
  namespaces: [],
  status: 'ready',
  error: null,
  component_count: 120,
  counts: { critical: 1, high: 0, medium: 2, low: 0, unknown: 0 },
  fixable_count: 2,
  created_at: '2026-11-01T09:00:00Z',
  analyzed_at: '2026-11-01T10:00:00Z',
  secret_count: 0,
  secrets_status: null,
  secrets_scanned_at: null,
  ...over,
})

const secret = (over: Partial<SecretRow> = {}): SecretRow => ({
  fingerprint: 'fp-aws-1',
  rule_id: 'aws-access-key-id',
  title: 'AWS Access Key',
  category: 'AWS',
  severity: 'HIGH',
  location: 'app/config/settings.py',
  file: 'app/config/settings.py',
  line: 12,
  masked: 'AKIA********',
  source_kind: 'image',
  layer: null,
  commit: null,
  remediation:
    'Revoke and rotate this key in AWS now. Then remove it from the image/repo and inject it at runtime (Kubernetes Secret / CI secret).',
  products: [
    { id: 1, product: 'chat-api', version: '1.2.0', source: 'registry' },
  ],
  ignored: false,
  ignored_reason: null,
  ...over,
})

const clusterSecret = secret({
  fingerprint: 'fp-cfg-1',
  rule_id: 'generic-credential',
  title: 'Credential in environment variable',
  category: 'kubernetes',
  severity: 'MEDIUM',
  location: 'Deployment/openwebui · container app · env OPENAI_API_KEY',
  file: null,
  line: null,
  masked: 'sk-p********',
  source_kind: 'cluster-config',
  remediation:
    'Move this value into a Kubernetes Secret and reference it with secretKeyRef.',
  products: [{ id: 3, product: 'apps', version: '', source: 'cluster-config' }],
})

const baseFix = {
  fix_available: true,
  required_version: '2.31.0',
  recommended_version: '2.32.3',
  verified: true,
  latest_version: '2.32.3',
  latest_clean: true,
  same_major: true,
  verification_note: null,
}

const row = (over: Partial<SbomFixRow> = {}): SbomFixRow => ({
  ecosystem: 'PyPI',
  package: 'requests',
  installed_version: '2.25.0',
  worst_severity: 'MEDIUM',
  counts: { critical: 0, high: 0, medium: 2, low: 0, unknown: 0 },
  issue_count: 2,
  unfixed_count: 0,
  action: 'upgrade',
  fix: baseFix,
  issues: [
    {
      id: 'GHSA-j8r2-6x86-q33q',
      aliases: ['CVE-2023-32681'],
      severity: 'MEDIUM',
      summary: 'Unintended leak of Proxy-Authorization header',
      url: 'https://osv.dev/vulnerability/GHSA-j8r2-6x86-q33q',
    },
    {
      id: 'GHSA-9wx4-h78v-vm56',
      aliases: [],
      severity: 'MEDIUM',
      summary: null,
      url: null,
    },
  ],
  products: [{ id: 1, product: 'chat-api', version: '1.2.0' }],
  ...over,
})

const verifiedRow = row()
const unverifiedRow = row({
  package: 'jackson-databind',
  ecosystem: 'Maven',
  installed_version: '2.9.0',
  worst_severity: 'HIGH',
  action: 'upgrade_unverified',
  issue_count: 3,
  unfixed_count: 1,
  fix: {
    ...baseFix,
    recommended_version: '3.0.0',
    verified: false,
    same_major: false,
    verification_note: 'Registry lookup not supported for Maven',
  },
  products: [
    { id: 1, product: 'chat-api', version: '1.2.0' },
    { id: 2, product: 'billing', version: '' },
    { id: 3, product: 'search', version: '4.0' },
  ],
})
const noFixRow = row({
  package: 'left-pad',
  ecosystem: 'npm',
  installed_version: '1.0.0',
  worst_severity: 'CRITICAL',
  action: 'no_fix',
  issue_count: 1,
  unfixed_count: 1,
  fix: {
    ...baseFix,
    fix_available: false,
    required_version: null,
    recommended_version: null,
    verified: false,
    same_major: null,
  },
})

const fixRow = (pkg: string) =>
  screen
    .getByText(pkg, { selector: '.sec-pkgname' })
    .closest('li') as HTMLElement

/** Let in-flight API promises settle inside act(). */
const flush = () =>
  act(async () => {
    await new Promise((r) => setTimeout(r, 0))
  })

beforeEach(() => {
  vi.resetAllMocks()
  h.confirm.mockResolvedValue(true)
  mocked.getSbomStatus.mockResolvedValue(status)
  mocked.getSbomSummary.mockResolvedValue(summary)
  mocked.listSbomDocuments.mockResolvedValue([
    doc(),
    doc({ id: 2, product: 'billing', version: '' }),
  ])
  mocked.listSbomFixes.mockResolvedValue([noFixRow, unverifiedRow, verifiedRow])
  mocked.getSbomScanState.mockResolvedValue(scanIdle())
  mocked.listSbomSecrets.mockResolvedValue([secret(), clusterSecret])
})

afterEach(() => {
  vi.useRealTimers()
})

describe('scan bar', () => {
  it('shows the last scan, the next automatic scan and new findings', async () => {
    render(<ManagementSecurity />)
    expect(await screen.findByText('10 min ago')).toBeTruthy()
    expect(screen.getByText('Next automatic scan in 5 h 50 min')).toBeTruthy()
    expect(screen.getByText('2 new issues')).toBeTruthy()
    const btn = screen.getByRole('button', {
      name: 'Run scan now',
    }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
  })

  it('shows a short error line when the last scan failed', async () => {
    mocked.getSbomScanState.mockResolvedValue({
      ...scanIdle(),
      last_result: 'failed',
      error: 'OSV unreachable',
    })
    render(<ManagementSecurity />)
    expect(
      await screen.findByText('Last scan failed: OSV unreachable'),
    ).toBeTruthy()
    expect(screen.queryByText('2 new issues')).toBeNull()
  })

  it('counts new leaked credentials in the new-issues pill', async () => {
    mocked.getSbomScanState.mockResolvedValue({
      ...scanIdle(),
      new_vulnerabilities: 1,
      new_secrets: 2,
    })
    render(<ManagementSecurity />)
    expect(await screen.findByText('3 new issues')).toBeTruthy()
  })

  it('Run scan now starts a scan and shows progress', async () => {
    mocked.runSbomScanNow.mockResolvedValue({
      ...scanIdle(),
      status: 'running',
      trigger: 'manual',
      documents_total: 6,
      documents_done: 3,
    })
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Run scan now' }))
    await screen.findByText('Scanning… 3/6 products')
    expect(mocked.runSbomScanNow).toHaveBeenCalledTimes(1)
    const btn = screen.getByRole('button', {
      name: 'Run scan now',
    }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
  })

  it('says so when a scan is already running (409)', async () => {
    mocked.runSbomScanNow.mockRejectedValue(
      Object.assign(new Error('conflict'), {
        isAxiosError: true,
        response: { status: 409, data: { detail: 'already running' } },
      }),
    )
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Run scan now' }))
    await screen.findByText('A scan is already running.')
  })
})

describe('what to fix', () => {
  it('shows the summary strip with severity counts and packages to upgrade', async () => {
    const { container } = render(<ManagementSecurity />)
    await screen.findByText('requests')
    const strip = container.querySelector('.sec-strip')?.textContent || ''
    expect(strip).toContain('Critical 3')
    expect(strip).toContain('High 7')
    expect(strip).toContain('Medium 11')
    expect(strip).toContain('Low 2')
    expect(strip).toContain('3 packages to upgrade')
  })

  it('renders a verified upgrade row', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('requests')
    const li = fixRow('requests')
    const text = li.textContent || ''
    expect(text).toContain('PyPI')
    expect(text).toContain('2.25.0 → 2.32.3')
    expect(text).toContain('Fixes 2 issues')
    expect(text).toContain('chat-api 1.2.0')
    expect(text).not.toContain('Major upgrade')
    const badge = within(li).getByText('✓ Verified')
    expect(badge.getAttribute('title')).toBe(
      'Published, and has no known vulnerabilities',
    )
  })

  it('renders an unverified major upgrade with unfixed issues', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('jackson-databind')
    const li = fixRow('jackson-databind')
    const text = li.textContent || ''
    expect(text).toContain('2.9.0 → 3.0.0')
    expect(text).toContain('Major upgrade')
    expect(text).toContain('1 issue still unfixed upstream')
    expect(text).toContain('Fixes 2 issues')
    expect(within(li).getByText('Not verified').getAttribute('title')).toBe(
      'Registry lookup not supported for Maven',
    )
    // Two product chips, then "+1".
    expect(within(li).getByText('+1').getAttribute('title')).toBe('search 4.0')
  })

  it('renders a no-fix row', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('left-pad')
    const text = fixRow('left-pad').textContent || ''
    expect(text).toContain('1.0.0')
    expect(text).toContain('No fix released yet')
    expect(text).toContain('1 issue')
    expect(text).not.toContain('Fixes')
    expect(text).not.toContain('Major upgrade')
  })

  it('expands a row to list its issues with advisory links', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('requests')
    const head = within(fixRow('requests')).getAllByRole('button')[0]
    expect(head.getAttribute('aria-expanded')).toBe('false')
    expect(
      screen.queryByRole('link', { name: 'GHSA-j8r2-6x86-q33q' }),
    ).toBeNull()

    fireEvent.click(head)
    expect(head.getAttribute('aria-expanded')).toBe('true')
    const link = screen.getByRole('link', { name: 'GHSA-j8r2-6x86-q33q' })
    expect(link.getAttribute('href')).toBe(
      'https://osv.dev/vulnerability/GHSA-j8r2-6x86-q33q',
    )
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    const issues = fixRow('requests').textContent || ''
    expect(issues).toContain('CVE-2023-32681')
    expect(issues).toContain('Unintended leak of Proxy-Authorization header')
    expect(issues).toContain('GHSA-9wx4-h78v-vm56')

    fireEvent.click(head)
    expect(head.getAttribute('aria-expanded')).toBe('false')
  })

  it('filters by severity and package name client-side', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('requests')
    const group = screen.getByRole('group', { name: 'Filter by severity' })

    fireEvent.click(within(group).getByRole('button', { name: 'Critical' }))
    expect(screen.getByText('left-pad')).toBeTruthy()
    expect(screen.queryByText('requests')).toBeNull()
    expect(screen.queryByText('jackson-databind')).toBeNull()

    fireEvent.click(within(group).getByRole('button', { name: 'Low' }))
    expect(screen.getByText('Nothing matches these filters.')).toBeTruthy()

    fireEvent.click(within(group).getByRole('button', { name: 'All' }))
    fireEvent.change(screen.getByLabelText('Search packages'), {
      target: { value: 'JACK' },
    })
    expect(screen.getByText('jackson-databind')).toBeTruthy()
    expect(screen.queryByText('requests')).toBeNull()
    expect(mocked.listSbomFixes).toHaveBeenCalledTimes(1)
  })

  it('passes product_id to the API when a product is picked', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('requests')
    expect(mocked.listSbomFixes).toHaveBeenLastCalledWith(undefined)
    mocked.listSbomFixes.mockResolvedValue([verifiedRow])
    fireEvent.change(screen.getByLabelText('Filter by product'), {
      target: { value: '2' },
    })
    await waitFor(() =>
      expect(mocked.listSbomFixes).toHaveBeenLastCalledWith(2),
    )
    await waitFor(() => expect(screen.queryByText('left-pad')).toBeNull())
    // The strip keeps the all-products count.
    expect(document.querySelector('.sec-strip')?.textContent || '').toContain(
      '3 packages to upgrade',
    )
    await flush()
  })

  it('asks to add a product when there are none', async () => {
    mocked.listSbomDocuments.mockResolvedValue([])
    mocked.listSbomFixes.mockResolvedValue([])
    mocked.listSbomRegistryImages.mockResolvedValue({
      registry_host: 'weaverai-registry.local',
      images: [],
      error: null,
    })
    render(<ManagementSecurity />)
    expect(await screen.findByText('Add a product to start')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Add product' }))
    expect(screen.getByRole('dialog', { name: 'Add product' })).toBeTruthy()
    expect(screen.getByText('From the registry')).toBeTruthy()
    expect(screen.getByText('From the cluster')).toBeTruthy()
    expect(screen.getByText('Upload a file')).toBeTruthy()
    await screen.findByText('No images in the registry.')
  })

  it('says nothing to fix when products have no vulnerabilities', async () => {
    mocked.listSbomFixes.mockResolvedValue([])
    render(<ManagementSecurity />)
    expect(
      await screen.findByText('Nothing to fix — no known vulnerabilities.'),
    ).toBeTruthy()
  })

  it('polls every 3s while an SBOM is busy and stops once it is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mocked.listSbomDocuments
      .mockResolvedValueOnce([doc({ status: 'analyzing' })])
      .mockResolvedValue([doc({ status: 'ready' })])
    render(<ManagementSecurity />)
    await screen.findByText('Working…')
    expect(mocked.listSbomDocuments).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
    })
    expect(mocked.listSbomDocuments).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Working…')).toBeNull()
    // Work finished: the fix list reloads once.
    expect(mocked.listSbomFixes).toHaveBeenCalledTimes(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 3)
    })
    expect(mocked.listSbomDocuments).toHaveBeenCalledTimes(2)
  })
})

describe('products', () => {
  it('lists products and jumps to their fixes', async () => {
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))
    const r = screen
      .getByRole('button', { name: 'View fixes for chat-api 1.2.0' })
      .closest('tr') as HTMLElement
    expect(r.textContent).toContain('Registry')
    expect(r.textContent).toContain('Ready')
    expect(r.textContent).toContain('2 to upgrade')

    fireEvent.click(
      screen.getByRole('button', { name: 'View fixes for chat-api 1.2.0' }),
    )
    await waitFor(() =>
      expect(mocked.listSbomFixes).toHaveBeenLastCalledWith(1),
    )
    expect(
      (screen.getByLabelText('Filter by product') as HTMLSelectElement).value,
    ).toBe('1')
    await flush()
  })

  it('shows a failed product with its error', async () => {
    mocked.listSbomDocuments.mockResolvedValue([
      doc({ status: 'error', error: 'OSV timed out' }),
    ])
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))
    expect(screen.getByText('Failed').getAttribute('title')).toBe(
      'OSV timed out',
    )
  })

  it('exports and deletes from the row menu', async () => {
    mocked.exportSbomDocument.mockResolvedValue(undefined)
    mocked.deleteSbomDocument.mockResolvedValue(undefined)
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))

    const menuBtn = screen.getByRole('button', {
      name: 'More actions for chat-api 1.2.0',
    })
    fireEvent.click(menuBtn)
    expect(menuBtn.getAttribute('aria-expanded')).toBe('true')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export SBOM' }))
    await waitFor(() =>
      expect(mocked.exportSbomDocument).toHaveBeenCalledWith(
        1,
        'chat-api-sbom.json',
      ),
    )
    expect(screen.queryByRole('menu')).toBeNull()

    fireEvent.click(menuBtn)
    const del = screen.getByRole('menuitem', {
      name: 'Delete',
    }) as HTMLButtonElement
    await waitFor(() => expect(del.disabled).toBe(false))
    fireEvent.click(del)
    await waitFor(() =>
      expect(mocked.deleteSbomDocument).toHaveBeenCalledWith(1),
    )
    expect(h.confirm).toHaveBeenCalled()
    await flush()
  })

  it('shows availability notes inside the Add product modal only', async () => {
    mocked.getSbomStatus.mockResolvedValue({
      ...status,
      trivy_available: false,
      trivy_operator_installed: false,
    })
    mocked.listSbomRegistryImages.mockResolvedValue({
      registry_host: 'weaverai-registry.local',
      images: [],
      error: null,
    })
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))
    expect(screen.queryByText(/trivy-operator is not installed/)).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    expect(
      within(dialog).getByText(/trivy-operator is not installed/),
    ).toBeTruthy()
    expect(within(dialog).getByText(/Trivy isn't available/)).toBeTruthy()
    expect(
      (
        within(dialog).getByRole('button', {
          name: 'Import from cluster',
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true)
    await within(dialog).findByText('No images in the registry.')
  })
})

const secretItem = (title: string) =>
  screen
    .getByText(title, { selector: '.sec-secret-title' })
    .closest('li') as HTMLElement

const openSecrets = async () => {
  render(<ManagementSecurity />)
  fireEvent.click(
    await screen.findByRole('button', { name: 'Leaked credentials' }),
  )
  await screen.findByText('AWS Access Key')
}

const conflict = (detail: string) =>
  Object.assign(new Error('conflict'), {
    isAxiosError: true,
    response: { status: 409, data: { detail } },
  })

describe('leaked credentials', () => {
  it('shows the count in the summary strip, red when above zero', async () => {
    const { container, unmount } = render(<ManagementSecurity />)
    await screen.findByText('requests')
    const stat = container.querySelector('.sec-stat--secrets') as HTMLElement
    expect(stat.textContent).toBe('3 leaked credentials')
    expect(stat.classList.contains('is-alert')).toBe(true)
    unmount()

    mocked.getSbomSummary.mockResolvedValue({
      ...summary,
      secrets: {
        critical: 0,
        high: 0,
        medium: 0,
        low: 0,
        unknown: 0,
        total: 0,
      },
    })
    const second = render(<ManagementSecurity />)
    await screen.findByText('requests')
    const zero = second.container.querySelector(
      '.sec-stat--secrets',
    ) as HTMLElement
    expect(zero.textContent).toBe('0 leaked credentials')
    expect(zero.classList.contains('is-alert')).toBe(false)
  })

  it('loads only when the tab is opened and renders a finding', async () => {
    render(<ManagementSecurity />)
    await screen.findByText('requests')
    expect(mocked.listSbomSecrets).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Leaked credentials' }))
    await screen.findByText('AWS Access Key')
    expect(mocked.listSbomSecrets).toHaveBeenCalledWith({
      productId: undefined,
      includeIgnored: false,
    })

    const li = secretItem('AWS Access Key')
    const text = li.textContent || ''
    expect(text).toContain('High')
    expect(text).toContain('chat-api 1.2.0')
    expect(text).toContain('app/config/settings.py:12')
    expect(text).toContain('Revoke and rotate this key in AWS now.')
    const masked = li.querySelector('.sec-masked') as HTMLElement
    expect(masked.textContent).toBe('AKIA********')
    expect(masked.getAttribute('dir')).toBe('ltr')
    // Location equal to the file is not repeated.
    expect(text.split('app/config/settings.py').length).toBe(2)

    const cfg = secretItem('Credential in environment variable')
    expect(cfg.textContent).toContain(
      'Deployment/openwebui · container app · env OPENAI_API_KEY',
    )
    expect(cfg.textContent).toContain('sk-p********')
    expect(cfg.textContent).toContain('Medium')
  })

  it('ignores a finding with a reason, then refreshes', async () => {
    mocked.ignoreSbomSecret.mockResolvedValue(undefined)
    await openSecrets()
    fireEvent.click(
      within(secretItem('AWS Access Key')).getByRole('button', {
        name: 'Ignore AWS Access Key',
      }),
    )
    const form = screen.getByRole('form', { name: 'Ignore AWS Access Key' })
    const input = within(form).getByLabelText('Why is this safe to ignore?')
    expect(document.activeElement).toBe(input)

    fireEvent.click(within(form).getByRole('button', { name: 'Ignore' }))
    expect(within(form).getByText('Enter a reason.')).toBeTruthy()
    expect(mocked.ignoreSbomSecret).not.toHaveBeenCalled()

    mocked.listSbomSecrets.mockResolvedValue([clusterSecret])
    fireEvent.change(input, { target: { value: '  test fixture ' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Ignore' }))
    await waitFor(() =>
      expect(mocked.ignoreSbomSecret).toHaveBeenCalledWith(
        'fp-aws-1',
        'test fixture',
      ),
    )
    await waitFor(() => expect(screen.queryByText('AWS Access Key')).toBeNull())
    expect(mocked.listSbomSecrets).toHaveBeenCalledTimes(2)
    // Summary is refreshed too, so the strip count updates.
    expect(mocked.getSbomSummary.mock.calls.length).toBeGreaterThan(1)
    await flush()
  })

  it('cancels the ignore form without calling the API', async () => {
    await openSecrets()
    fireEvent.click(
      screen.getByRole('button', { name: 'Ignore AWS Access Key' }),
    )
    const form = screen.getByRole('form', { name: 'Ignore AWS Access Key' })
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('form')).toBeNull()
    expect(mocked.ignoreSbomSecret).not.toHaveBeenCalled()
  })

  it('shows the backend error when ignoring fails', async () => {
    mocked.ignoreSbomSecret.mockRejectedValue(
      Object.assign(new Error('bad'), {
        isAxiosError: true,
        response: { status: 422, data: { detail: 'Reason is too long' } },
      }),
    )
    await openSecrets()
    fireEvent.click(
      screen.getByRole('button', { name: 'Ignore AWS Access Key' }),
    )
    const form = screen.getByRole('form', { name: 'Ignore AWS Access Key' })
    fireEvent.change(
      within(form).getByLabelText('Why is this safe to ignore?'),
      {
        target: { value: 'x' },
      },
    )
    fireEvent.click(within(form).getByRole('button', { name: 'Ignore' }))
    expect(await within(form).findByText('Reason is too long')).toBeTruthy()
  })

  it('shows ignored findings on request and un-ignores them', async () => {
    mocked.unignoreSbomSecret.mockResolvedValue(undefined)
    await openSecrets()
    mocked.listSbomSecrets.mockResolvedValue([
      secret({ ignored: true, ignored_reason: 'test fixture' }),
      clusterSecret,
    ])
    fireEvent.click(screen.getByLabelText('Show ignored'))
    await waitFor(() =>
      expect(mocked.listSbomSecrets).toHaveBeenLastCalledWith({
        productId: undefined,
        includeIgnored: true,
      }),
    )
    const li = await waitFor(() => {
      const el = secretItem('AWS Access Key')
      expect(el.textContent).toContain('Ignored: test fixture')
      return el
    })
    expect(li.classList.contains('is-ignored')).toBe(true)
    expect(
      within(li).queryByRole('button', { name: 'Ignore AWS Access Key' }),
    ).toBeNull()

    mocked.listSbomSecrets.mockResolvedValue([secret(), clusterSecret])
    fireEvent.click(
      within(li).getByRole('button', { name: 'Un-ignore AWS Access Key' }),
    )
    await waitFor(() =>
      expect(mocked.unignoreSbomSecret).toHaveBeenCalledWith('fp-aws-1'),
    )
    await waitFor(() =>
      expect(secretItem('AWS Access Key').textContent).not.toContain('Ignored'),
    )
    await flush()
  })

  it('filters by product (API) and by search (client-side)', async () => {
    await openSecrets()
    fireEvent.change(screen.getByLabelText('Search credentials'), {
      target: { value: 'OPENWEBUI' },
    })
    expect(screen.queryByText('AWS Access Key')).toBeNull()
    expect(screen.getByText('Credential in environment variable')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Search credentials'), {
      target: { value: 'nope' },
    })
    expect(screen.getByText('Nothing matches these filters.')).toBeTruthy()
    expect(mocked.listSbomSecrets).toHaveBeenCalledTimes(1)

    fireEvent.change(screen.getByLabelText('Filter credentials by product'), {
      target: { value: '2' },
    })
    await waitFor(() =>
      expect(mocked.listSbomSecrets).toHaveBeenLastCalledWith({
        productId: 2,
        includeIgnored: false,
      }),
    )
    await flush()
  })

  it('shows the empty state with what is scanned', async () => {
    mocked.listSbomSecrets.mockResolvedValue([])
    render(<ManagementSecurity />)
    fireEvent.click(
      await screen.findByRole('button', { name: 'Leaked credentials' }),
    )
    expect(await screen.findByText('No leaked credentials found.')).toBeTruthy()
    expect(
      screen.getByText(
        'Images in the registry, cluster workloads and configuration, and uploaded reports.',
      ),
    ).toBeTruthy()
  })
})

describe('products: credentials', () => {
  it('shows a red count, or a dash when not scanned, and links to the findings', async () => {
    mocked.listSbomDocuments.mockResolvedValue([
      doc({ secret_count: 2, secrets_status: 'ready' }),
      doc({ id: 2, product: 'billing', version: '', secrets_status: null }),
      doc({
        id: 3,
        product: 'search',
        version: '4.0',
        secret_count: 0,
        secrets_status: 'ready',
      }),
    ])
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))
    expect(
      screen.getByRole('columnheader', { name: 'Credentials' }),
    ).toBeTruthy()

    const cell = (label: string) =>
      (
        screen
          .getByRole('button', { name: `View fixes for ${label}` })
          .closest('tr') as HTMLElement
      ).querySelector('td[data-label="Credentials"]') as HTMLElement
    expect(cell('billing').textContent).toBe('—')
    expect(cell('search 4.0').textContent).toBe('None')
    const count = within(cell('chat-api 1.2.0')).getByRole('button', {
      name: 'View 2 leaked credentials in chat-api 1.2.0',
    })
    expect(count.textContent).toBe('2')
    expect(count.classList.contains('sec-cred-count')).toBe(true)

    fireEvent.click(count)
    await waitFor(() =>
      expect(mocked.listSbomSecrets).toHaveBeenLastCalledWith({
        productId: 1,
        includeIgnored: false,
      }),
    )
    expect(
      (
        screen.getByLabelText(
          'Filter credentials by product',
        ) as HTMLSelectElement
      ).value,
    ).toBe('1')
    await flush()
  })
})

describe('add product: credentials', () => {
  const openAdd = async () => {
    mocked.listSbomRegistryImages.mockResolvedValue({
      registry_host: 'weaverai-registry.local',
      images: [],
      error: null,
    })
    render(<ManagementSecurity />)
    fireEvent.click(await screen.findByRole('button', { name: 'Products' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await within(dialog).findByText('No images in the registry.')
    return dialog
  }

  const reportForm = (dialog: HTMLElement) =>
    within(dialog)
      .getByText('Upload secret report')
      .closest('form') as HTMLElement

  it('uploads a secret report and opens the findings', async () => {
    mocked.uploadSecretReport.mockResolvedValue(
      doc({ id: 9, source: 'upload', product: 'billing', version: '2.0' }),
    )
    const dialog = await openAdd()
    const form = reportForm(dialog)
    expect(
      within(form).getByText('Trivy or Gitleaks JSON, up to 20 MB.'),
    ).toBeTruthy()
    const file = new File(['[]'], 'gitleaks.json', { type: 'application/json' })
    fireEvent.change(within(form).getByLabelText('Secret report'), {
      target: { files: [file] },
    })
    fireEvent.change(within(form).getByLabelText('Product'), {
      target: { value: ' billing ' },
    })
    fireEvent.change(within(form).getByLabelText('Version (optional)'), {
      target: { value: '2.0' },
    })
    fireEvent.click(within(form).getByRole('button', { name: 'Upload' }))
    await waitFor(() =>
      expect(mocked.uploadSecretReport).toHaveBeenCalledWith(
        file,
        'billing',
        '2.0',
      ),
    )
    expect(
      await screen.findByText('Added the secret report for billing.'),
    ).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(
      screen
        .getByRole('button', { name: 'Leaked credentials' })
        .getAttribute('aria-pressed'),
    ).toBe('true')
    expect(mocked.uploadSbom).not.toHaveBeenCalled()
    await flush()
  })

  it('rejects a report over 20 MB before uploading', async () => {
    const dialog = await openAdd()
    const form = reportForm(dialog)
    const file = new File(['{}'], 'big.json', { type: 'application/json' })
    Object.defineProperty(file, 'size', { value: 21 * 1024 * 1024 })
    fireEvent.change(within(form).getByLabelText('Secret report'), {
      target: { files: [file] },
    })
    fireEvent.change(within(form).getByLabelText('Product'), {
      target: { value: 'billing' },
    })
    fireEvent.click(within(form).getByRole('button', { name: 'Upload' }))
    expect(
      within(form).getByText('The file is larger than 20 MB.'),
    ).toBeTruthy()
    expect(mocked.uploadSecretReport).not.toHaveBeenCalled()
  })

  it('scans the cluster configuration', async () => {
    mocked.scanClusterConfig.mockResolvedValue([
      doc({ id: 7, source: 'cluster-config', product: 'apps', version: '' }),
    ])
    const dialog = await openAdd()
    fireEvent.click(
      within(dialog).getByRole('button', {
        name: 'Scan cluster configuration',
      }),
    )
    expect(
      await screen.findByText('Checked cluster configuration in 1 namespace.'),
    ).toBeTruthy()
    expect(mocked.scanClusterConfig).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
    await flush()
  })

  it('shows the backend message when no cluster is connected (409)', async () => {
    mocked.scanClusterConfig.mockRejectedValue(
      conflict('No cluster connection is registered.'),
    )
    const dialog = await openAdd()
    fireEvent.click(
      within(dialog).getByRole('button', {
        name: 'Scan cluster configuration',
      }),
    )
    expect(
      await within(dialog).findByText('No cluster connection is registered.'),
    ).toBeTruthy()
    expect(screen.getByRole('dialog', { name: 'Add product' })).toBeTruthy()
  })
})

describe('helpers', () => {
  it('parses naive backend timestamps as UTC', () => {
    expect(parseServerDate('2026-11-03T06:00:00')?.toISOString()).toBe(
      '2026-11-03T06:00:00.000Z',
    )
    expect(parseServerDate('2026-11-03T06:00:00Z')?.toISOString()).toBe(
      '2026-11-03T06:00:00.000Z',
    )
    expect(parseServerDate(null)).toBeNull()
    const now = Date.parse('2026-11-03T12:00:00Z')
    expect(formatRelative('2026-11-03T11:55:00', now)).toBe('5 min ago')
    expect(formatRelative('2026-11-03T15:00:00', now)).toBe('in 3 h')
  })

  it('severityKey normalises backend values', () => {
    expect(severityKey('CRITICAL')).toBe('critical')
    expect(severityKey('MODERATE')).toBe('medium')
    expect(severityKey(null)).toBe('unknown')
    expect(severityKey('weird')).toBe('unknown')
  })

  it('tagFromRef ignores registry ports', () => {
    expect(tagFromRef('host:5000/repo:1.0')).toBe('1.0')
    expect(tagFromRef('host:5000/repo')).toBeNull()
  })
})
