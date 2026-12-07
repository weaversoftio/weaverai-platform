import { describe, it, expect } from 'vitest'
import { AxiosError } from 'axios'
import { isAuthRejection } from './authApi'

const err = (status?: number) =>
  new AxiosError(
    'x',
    undefined,
    undefined,
    undefined,
    status ? ({ status } as never) : undefined,
  )

describe('isAuthRejection', () => {
  it('is true only for explicit credential rejections', () => {
    expect(isAuthRejection(err(401))).toBe(true)
    expect(isAuthRejection(err(400))).toBe(true)
    expect(isAuthRejection(err(403))).toBe(true)
  })

  it('is false for outages and non-axios errors', () => {
    expect(isAuthRejection(err(503))).toBe(false)
    expect(isAuthRejection(err(502))).toBe(false)
    expect(isAuthRejection(err())).toBe(false) // network error, no response
    expect(isAuthRejection(new Error('boom'))).toBe(false)
  })
})
