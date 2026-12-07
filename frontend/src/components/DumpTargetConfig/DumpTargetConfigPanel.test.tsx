import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import DumpTargetConfigPanel from './DumpTargetConfigPanel'
import {
  healthySqlite,
  noCluster,
  noPodOpenWebui,
  notDumpable,
  postgresResolved,
} from './__fixtures__/diagnosis'
import { FeaturesProvider } from '@/contexts/FeaturesContext'
import type { AppConfig } from '@/types/domain'

const diagnoseDumpTarget = vi.fn()
const updateDumpTargetOverride = vi.fn()
const clearDumpTargetOverride = vi.fn()
const revealDumpTargetSecrets = vi.fn()
const getDumpableDatabases = vi.fn()

vi.mock('@/services/api', () => ({
  diagnoseDumpTarget: (...a: unknown[]) => diagnoseDumpTarget(...a),
  updateDumpTargetOverride: (...a: unknown[]) => updateDumpTargetOverride(...a),
  clearDumpTargetOverride: (...a: unknown[]) => clearDumpTargetOverride(...a),
  revealDumpTargetSecrets: (...a: unknown[]) => revealDumpTargetSecrets(...a),
  getDumpableDatabases: (...a: unknown[]) => getDumpableDatabases(...a),
}))

let mockIsAdmin = true
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

const confirmSpy = vi.fn(async () => true)
vi.mock('@/components/ConfirmDialog/ConfirmDialog', () => ({
  useConfirm: () => confirmSpy,
}))

function renderPanel(
  props: Partial<React.ComponentProps<typeof DumpTargetConfigPanel>> = {},
  config: Partial<AppConfig> = {},
) {
  return render(
    <FeaturesProvider config={{ backup_enabled: true, ...config } as AppConfig}>
      <MemoryRouter>
        <DumpTargetConfigPanel dbName="open-webui" {...props} />
      </MemoryRouter>
    </FeaturesProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockIsAdmin = true
  confirmSpy.mockResolvedValue(true)
  diagnoseDumpTarget.mockResolvedValue(healthySqlite())
  getDumpableDatabases.mockResolvedValue([])
})

describe('DumpTargetConfigPanel — healthy target', () => {
  it('reads calm: no override markers anywhere', async () => {
    const { container } = renderPanel()
    expect(await screen.findByText('Resolved')).toBeInTheDocument()
    // The no-clutter contract: driver-default/component-row/fallback are the
    // overwhelming majority of fields and must carry no marker at all.
    expect(container.querySelectorAll('.dtc-marker--override')).toHaveLength(0)
    expect(container.querySelectorAll('.dtc-field--bad')).toHaveLength(0)
  })

  it('shows the resolved locator once expanded', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(
      await screen.findByRole('button', {
        name: /show resolved dump config/i,
      }),
    )
    expect(
      screen.getByText('app.kubernetes.io/instance=open-webui'),
    ).toBeInTheDocument()
    expect(screen.getByText('open-webui-6d9f7c4b8-x2kql')).toBeInTheDocument()
    expect(screen.getByText('/app/backend/data/webui.db')).toBeInTheDocument()
  })

  it('starts collapsed when healthy', async () => {
    renderPanel()
    expect(
      await screen.findByRole('button', { name: /show resolved dump config/i }),
    ).toHaveAttribute('aria-expanded', 'false')
  })
})

describe('DumpTargetConfigPanel — no pod matched', () => {
  beforeEach(() => {
    diagnoseDumpTarget.mockResolvedValue(noPodOpenWebui())
  })

  it('auto-expands and blames exactly one field', async () => {
    const { container } = renderPanel()
    expect(await screen.findByText('No pod matched')).toBeInTheDocument()
    // Forced open, and the toggle is removed rather than left useless: the
    // failure is the whole reason the panel is on screen.
    expect(container.querySelector('.dtc-body')).not.toBeNull()
    // The top-level toggle only (the credentials sub-region keeps its own).
    expect(
      container.querySelector('.dtc-expander:not(.dtc-expander--sub)'),
    ).toBeNull()
    const bad = container.querySelectorAll('.dtc-field--bad')
    expect(bad).toHaveLength(1)
    expect(bad[0].textContent).toMatch(/label selector/i)
  })

  it('renders the failure message in full, never truncated', async () => {
    const full = noPodOpenWebui().message as string
    expect(full.length).toBeGreaterThan(80)
    const { container } = renderPanel()
    await screen.findByText('No pod matched')
    // The whole string, tail included — not the first 80 characters.
    const pre = container.querySelector('.dtc-fail-msg')
    expect(pre?.textContent).toBe(full)
    expect(pre?.textContent).toContain('/api/database-dumps/config/open-webui')
  })

  it('lists near-miss releases ranked by pod count', async () => {
    const { container } = renderPanel()
    await screen.findByText('No pod matched')
    const nearMiss = container.querySelector('.dtc-nearmiss')
    expect(nearMiss).not.toBeNull()
    const releases = nearMiss!.querySelectorAll('.dtc-nearmiss-name')
    // Ranked by pod count, so the 3-pod release leads.
    expect(releases[0].textContent).toBe('open-webui-app')
    expect(nearMiss!.textContent).toContain('3 pods')
    expect(nearMiss!.textContent).toContain('11 pods')
  })

  it('"Use this release" prefills the edit form without saving', async () => {
    const user = userEvent.setup()
    renderPanel()
    const buttons = await screen.findAllByRole('button', {
      name: /use this release/i,
    })
    await user.click(buttons[0])
    const input = screen.getByLabelText('Helm release') as HTMLInputElement
    expect(input.value).toBe('open-webui-app')
    expect(updateDumpTargetOverride).not.toHaveBeenCalled()
  })

  it('saving names the newly matched pod', async () => {
    const user = userEvent.setup()
    updateDumpTargetOverride.mockResolvedValue(
      healthySqlite({
        pod: 'open-webui-app-7c4bd-9v2l',
        matched_pods: [
          {
            name: 'open-webui-app-7c4bd-9v2l',
            phase: 'Running',
            containers: ['open-webui'],
            node: 'n1',
            ready: true,
          },
        ],
      }),
    )
    renderPanel()
    const buttons = await screen.findAllByRole('button', {
      name: /use this release/i,
    })
    await user.click(buttons[0])
    await user.click(screen.getByRole('button', { name: /save & re-check/i }))

    await waitFor(() =>
      expect(updateDumpTargetOverride).toHaveBeenCalledWith(
        'open-webui',
        'db',
        expect.objectContaining({ release_name: 'open-webui-app' }),
      ),
    )
    expect(
      await screen.findByText(/now matches pod open-webui-app-7c4bd-9v2l/i),
    ).toBeInTheDocument()
  })

  it('keeps the draft and marks the field when the server rejects it', async () => {
    const user = userEvent.setup()
    updateDumpTargetOverride.mockRejectedValue({
      isAxiosError: true,
      response: {
        status: 400,
        data: {
          detail: {
            detail: 'label_selector: invalid selector term',
            field_errors: { label_selector: 'invalid selector term' },
          },
        },
      },
      message: 'Request failed',
    })
    const { container } = renderPanel()
    const buttons = await screen.findAllByRole('button', {
      name: /use this release/i,
    })
    await user.click(buttons[0])
    await user.click(screen.getByRole('button', { name: /save & re-check/i }))

    // Reported per-input, not only as a banner.
    await waitFor(() =>
      expect(container.querySelector('.dtc-edit-error')).not.toBeNull(),
    )
    expect(container.querySelector('.dtc-edit')).not.toBeNull()
    const input = screen.getByLabelText('Helm release') as HTMLInputElement
    expect(input.value).toBe('open-webui-app')
  })
})

describe('DumpTargetConfigPanel — override management', () => {
  beforeEach(() => {
    diagnoseDumpTarget.mockResolvedValue(noPodOpenWebui())
  })

  it('counts overrides in the header', async () => {
    renderPanel()
    expect(await screen.findByText('1 override')).toBeInTheDocument()
  })

  it('reset all clears the whole override after confirming', async () => {
    const user = userEvent.setup()
    clearDumpTargetOverride.mockResolvedValue(healthySqlite())
    renderPanel()
    await user.click(
      await screen.findByRole('button', { name: /edit target/i }),
    )
    await user.click(
      screen.getByRole('button', { name: /reset all to defaults/i }),
    )
    await waitFor(() =>
      expect(clearDumpTargetOverride).toHaveBeenCalledWith('open-webui', 'db'),
    )
    expect(confirmSpy).toHaveBeenCalled()
  })
})

describe('DumpTargetConfigPanel — credentials', () => {
  beforeEach(() => {
    diagnoseDumpTarget.mockResolvedValue(postgresResolved())
  })

  it('reveals then re-hides the password for an admin', async () => {
    const user = userEvent.setup()
    revealDumpTargetSecrets.mockResolvedValue({
      db_name: 'percona-postgres',
      method: 'db',
      password: 'sup3rsecret',
      password_source: 'secret',
      creds: {},
      dump_command: "PGPASSWORD='sup3rsecret' pg_dump",
      restore_command: null,
      probed: true,
      probe_error: null,
    })
    renderPanel({ dbName: 'percona-postgres' })
    // Secrets live behind two disclosures: the panel body, then the
    // credentials sub-region.
    await user.click(
      await screen.findByRole('button', { name: /show resolved dump config/i }),
    )
    await user.click(
      screen.getByRole('button', { name: /credentials & dump command/i }),
    )
    expect(screen.queryByText('sup3rsecret')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^reveal$/i }))
    expect(await screen.findByText('sup3rsecret')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^hide$/i }))
    await waitFor(() =>
      expect(screen.queryByText('sup3rsecret')).not.toBeInTheDocument(),
    )
  })

  it('hides edit and reveal from non-admins', async () => {
    mockIsAdmin = false
    renderPanel({ dbName: 'percona-postgres' })
    await screen.findByText('Resolved')
    expect(
      screen.queryByRole('button', { name: /edit target/i }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /^reveal$/i }),
    ).not.toBeInTheDocument()
    expect(revealDumpTargetSecrets).not.toHaveBeenCalled()
  })
})

describe('DumpTargetConfigPanel — degraded states', () => {
  it('renders the static half with no cluster and no near-miss', async () => {
    diagnoseDumpTarget.mockResolvedValue(noCluster())
    const { container } = renderPanel()
    expect(await screen.findByText('No cluster')).toBeInTheDocument()
    expect(
      screen.getByText('app.kubernetes.io/instance=open-webui'),
    ).toBeInTheDocument()
    expect(container.querySelector('.dtc-nearmiss')).toBeNull()
  })

  it('renders nothing for a target with no driver in card variant', async () => {
    diagnoseDumpTarget.mockResolvedValue(notDumpable())
    const { container } = renderPanel({
      dbName: 'grafana',
      variant: 'card',
      hideWhenUnsupported: true,
    })
    await waitFor(() => expect(diagnoseDumpTarget).toHaveBeenCalled())
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })

  it('surfaces a diagnose failure with a retry', async () => {
    const user = userEvent.setup()
    diagnoseDumpTarget.mockRejectedValueOnce(new Error('boom'))
    renderPanel()
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    diagnoseDumpTarget.mockResolvedValue(healthySqlite())
    await user.click(screen.getByRole('button', { name: /retry/i }))
    expect(await screen.findByText('Resolved')).toBeInTheDocument()
  })

  it('renders nothing and never probes when the backup flag is off', async () => {
    const { container } = renderPanel({}, { backup_enabled: false })
    await waitFor(() => expect(container).toBeEmptyDOMElement())
    expect(diagnoseDumpTarget).not.toHaveBeenCalled()
  })
})
