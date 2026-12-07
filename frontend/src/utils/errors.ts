import axios from 'axios'

/**
 * Extract a human-readable message from an unknown thrown value.
 *
 * Order of preference:
 *  1. A FastAPI-style `{ detail }` body on an Axios error response.
 *  2. The Axios/Error `message`.
 *  3. The provided `fallback`.
 *
 * Use in `catch (err) { ... }` blocks where `err` is typed `unknown` under
 * strict mode, replacing the old `err.response?.data?.detail || err.message`.
 */
export function getErrorMessage(
  err: unknown,
  fallback = 'An unexpected error occurred',
): string {
  if (axios.isAxiosError(err)) {
    const detail = (err.response?.data as { detail?: unknown } | undefined)
      ?.detail
    if (typeof detail === 'string' && detail) return detail
    if (detail != null) return String(detail)
    return err.message || fallback
  }
  if (err instanceof Error) return err.message || fallback
  if (typeof err === 'string' && err) return err
  return fallback
}
