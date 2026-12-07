import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import CredentialsLink from './CredentialsLink'

const none = { credentials_url: null, credentials_url_source: null }

const setup = (
  props: Partial<React.ComponentProps<typeof CredentialsLink>> = {},
) => {
  const onSave = vi.fn().mockResolvedValue(none)
  render(
    <CredentialsLink
      appName="LiteLLM"
      vaultwardenUrl="https://vault.example.io"
      current={none}
      canEdit
      onSave={onSave}
      {...props}
    />,
  )
  return onSave
}

describe('CredentialsLink', () => {
  it('falls back to a vault search for the app name', () => {
    setup()
    expect(
      screen.getByRole('link', { name: /credentials/i }).getAttribute('href'),
    ).toBe('https://vault.example.io/#/vault?search=LiteLLM')
  })

  it('renders nothing when there is no link and no vault URL', () => {
    setup({ vaultwardenUrl: '' })
    expect(screen.queryByRole('link', { name: /credentials/i })).toBeNull()
  })

  it('validates https before enabling Save and Test', () => {
    setup()
    fireEvent.click(
      screen.getByRole('button', { name: /edit credentials link/i }),
    )
    const input = screen.getByLabelText('Credentials link')
    fireEvent.change(input, { target: { value: 'http://insecure.example.io' } })
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(screen.queryByRole('link', { name: /test/i })).toBeNull()
    fireEvent.change(input, { target: { value: 'https://vault.example.io/x' } })
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
    expect(screen.getByRole('link', { name: /test/i })).toHaveAttribute(
      'target',
      '_blank',
    )
  })

  it('saves the trimmed link and closes the panel', async () => {
    const onSave = setup()
    fireEvent.click(
      screen.getByRole('button', { name: /edit credentials link/i }),
    )
    fireEvent.change(screen.getByLabelText('Credentials link'), {
      target: { value: '  https://vault.example.io/x  ' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith('https://vault.example.io/x'),
    )
    await waitFor(() =>
      expect(screen.queryByLabelText('Credentials link')).toBeNull(),
    )
  })

  it('shows the server error and keeps the panel open', async () => {
    const onSave = vi
      .fn()
      .mockRejectedValue(new Error('Link must be a full https:// URL'))
    setup({ onSave })
    fireEvent.click(
      screen.getByRole('button', { name: /edit credentials link/i }),
    )
    fireEvent.change(screen.getByLabelText('Credentials link'), {
      target: { value: 'https://ok.example.io' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('full https://')
    expect(screen.getByLabelText('Credentials link')).toBeInTheDocument()
  })

  it('Reset is only available for an override and clears it', async () => {
    const onSave = setup({
      current: {
        credentials_url: 'https://vault.example.io/x',
        credentials_url_source: 'override',
      },
    })
    fireEvent.click(
      screen.getByRole('button', { name: /edit credentials link/i }),
    )
    expect(screen.getByLabelText('Credentials link')).toHaveValue(
      'https://vault.example.io/x',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Reset to default' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(null))
  })

  it('disables Reset when the link comes from the catalog', () => {
    setup({
      current: {
        credentials_url: 'https://cat.example.io/x',
        credentials_url_source: 'catalog',
      },
    })
    fireEvent.click(
      screen.getByRole('button', { name: /edit credentials link/i }),
    )
    expect(
      screen.getByRole('button', { name: 'Reset to default' }),
    ).toBeDisabled()
    expect(screen.getByLabelText('Credentials link')).toHaveValue('')
  })

  it('hides the editor from non-admins', () => {
    setup({ canEdit: false })
    expect(
      screen.queryByRole('button', { name: /edit credentials link/i }),
    ).toBeNull()
  })
})
