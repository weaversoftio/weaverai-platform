import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { Skill } from '@/types/domain'
import InstalledSkills from './InstalledSkills'

const mockListSkills = vi.fn()
vi.mock('@/services/api', () => ({
  listSkills: (...a: unknown[]) => mockListSkills(...a),
}))

let mockIsAdmin = true
vi.mock('@/auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: mockIsAdmin, isViewer: !mockIsAdmin }),
}))

const skill = (over: Partial<Skill>): Skill => ({
  name: 'pdf-forms',
  description: 'Use when filling PDF forms.',
  latest_version: '0.1.0',
  versions: ['0.1.0'],
  tags: [],
  source_type: 'upload',
  attached_count: 0,
  ...over,
})

const SKILLS: Skill[] = [
  skill({ name: 'pdf-forms', description: 'Use when filling PDF forms.', tags: ['docs'] }),
  skill({
    name: 'sql-tuning',
    description: 'Use when tuning slow queries.',
    source_type: 'marketplace',
    attached_count: 2,
  }),
  skill({
    name: 'kubectl-triage',
    description: 'Use when a workload is unhealthy.',
    source_type: 'seed',
  }),
]

function renderList() {
  return render(
    <MemoryRouter>
      <InstalledSkills onUpload={() => {}} />
    </MemoryRouter>,
  )
}

const cardNames = () =>
  screen.getAllByRole('button').map((b) => b.textContent || '')

describe('InstalledSkills', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockIsAdmin = true
    mockListSkills.mockResolvedValue(SKILLS)
  })

  it('lists every installed skill', async () => {
    renderList()
    await screen.findByText('pdf-forms')
    expect(screen.getByText('sql-tuning')).toBeInTheDocument()
    expect(screen.getByText('kubectl-triage')).toBeInTheDocument()
  })

  it('filters on the description, not just the name', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('pdf-forms')

    await user.type(screen.getByRole('searchbox', { name: /search skills/i }), 'slow queries')

    await waitFor(() => expect(screen.queryByText('pdf-forms')).not.toBeInTheDocument())
    expect(screen.getByText('sql-tuning')).toBeInTheDocument()
  })

  it('filters by source', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('pdf-forms')

    await user.click(screen.getByRole('button', { name: 'Bundled' }))

    await waitFor(() => expect(screen.queryByText('pdf-forms')).not.toBeInTheDocument())
    expect(screen.getByText('kubectl-triage')).toBeInTheDocument()
  })

  it('filters by attachment state', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('pdf-forms')

    await user.click(screen.getByRole('button', { name: 'Attached' }))

    await waitFor(() => expect(screen.queryByText('pdf-forms')).not.toBeInTheDocument())
    expect(screen.getByText('sql-tuning')).toBeInTheDocument()
  })

  it('offers a way out when filters match nothing', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('pdf-forms')

    await user.type(screen.getByRole('searchbox', { name: /search skills/i }), 'zzzz')
    expect(await screen.findByText(/no skills match your filters/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /clear filters/i }))
    expect(await screen.findByText('pdf-forms')).toBeInTheDocument()
  })

  it('prompts an admin to upload when nothing is installed', async () => {
    mockListSkills.mockResolvedValue([])
    renderList()
    expect(await screen.findByText(/no skills installed/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /upload a skill/i })).toBeInTheDocument()
  })

  it('tells a viewer to ask an admin instead of offering upload', async () => {
    mockIsAdmin = false
    mockListSkills.mockResolvedValue([])
    renderList()
    expect(await screen.findByText(/ask an administrator/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /upload a skill/i })).not.toBeInTheDocument()
  })

  it('surfaces a load failure with a retry', async () => {
    mockListSkills.mockRejectedValue(new Error('boom'))
    renderList()
    expect(await screen.findByText('boom')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument()
  })

  it('shows the attached count on a card', async () => {
    renderList()
    await screen.findByText('sql-tuning')
    expect(cardNames().some((t) => t.includes('attached ×2'))).toBe(true)
  })
})
