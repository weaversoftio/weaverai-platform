import { describe, it, expect, beforeEach } from 'vitest'
import {
  V1_HOME,
  defaultUiRedirect,
  getUiBase,
  postLoginPath,
  preferredUi,
  rememberUiBase,
  setPreferredUi,
  uiSwitchPath,
} from './uiBase'

describe('uiBase', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
  })

  it('detects v2 paths only', () => {
    expect(getUiBase('/v2')).toBe('/v2')
    expect(getUiBase('/v2/cluster/overview')).toBe('/v2')
    expect(getUiBase('/')).toBe('')
    expect(getUiBase('/v2x')).toBe('')
    expect(getUiBase('/cluster/overview')).toBe('')
  })

  it('returns after login to the UI last seen, else the preferred one (v2 by default)', () => {
    expect(postLoginPath()).toBe('/v2/')
    setPreferredUi('v1')
    expect(postLoginPath()).toBe(V1_HOME)
    setPreferredUi('v2')
    rememberUiBase('/v2/management')
    expect(postLoginPath()).toBe('/v2/')
    rememberUiBase('/auth/callback')
    expect(postLoginPath()).toBe('/v2/')
    rememberUiBase('/management')
    expect(postLoginPath()).toBe(V1_HOME)
  })

  it('does not remember the UI from / or /login', () => {
    rememberUiBase('/v2/management')
    rememberUiBase('/login')
    rememberUiBase('/')
    expect(postLoginPath()).toBe('/v2/')
    sessionStorage.clear()
    rememberUiBase('/login')
    expect(postLoginPath()).toBe('/v2/')
  })

  it('maps the current page to the same page in the other UI', () => {
    expect(uiSwitchPath('v2', '/')).toBe('/v2/')
    expect(uiSwitchPath('v2', '/cluster/overview')).toBe('/v2/cluster/overview')
    expect(uiSwitchPath('v1', '/v2')).toBe(V1_HOME)
    expect(uiSwitchPath('v1', '/v2/')).toBe(V1_HOME)
    expect(uiSwitchPath('v1', '/v2/cluster/overview')).toBe('/cluster/overview')
  })

  it('keeps the query string and hash when switching', () => {
    expect(uiSwitchPath('v2', '/categories/custom/x', '?a=1', '#top')).toBe(
      '/v2/categories/custom/x?a=1#top',
    )
    expect(uiSwitchPath('v1', '/v2/categories/custom/x', '?a=1', '#top')).toBe(
      '/categories/custom/x?a=1#top',
    )
  })

  it('does not treat a lookalike prefix as the v2 base', () => {
    expect(uiSwitchPath('v1', '/v2x/page')).toBe('/v2x/page')
    expect(uiSwitchPath('v2', '/v2x/page')).toBe('/v2/v2x/page')
  })

  it('defaults to v2 and sends classic URLs there, keeping the page, until V1 is chosen', () => {
    expect(preferredUi()).toBe('v2')
    expect(defaultUiRedirect('/', '', '')).toBe('/v2/')
    expect(defaultUiRedirect('/login', '', '')).toBeNull()
    expect(defaultUiRedirect('/loginx', '', '')).toBe('/v2/loginx')
    expect(defaultUiRedirect('/inference/models', '?a=1', '#x')).toBe(
      '/v2/inference/models?a=1#x',
    )
    expect(defaultUiRedirect('/v2/inference/models')).toBeNull()
    expect(defaultUiRedirect('/auth/callback', '?code=1')).toBeNull()
    setPreferredUi('v1')
    expect(preferredUi()).toBe('v1')
    expect(defaultUiRedirect('/inference/models')).toBeNull()
  })
})
