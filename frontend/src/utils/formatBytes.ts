/**
 * Human-readable byte size (binary KiB/MiB/GiB).
 *
 * Values of 100 or more in their unit drop the fraction ("260 MiB", not
 * "260.0 MiB") so the string stays short enough for compact stat cells.
 */
export function formatBytes(n: number | null | undefined, decimals = 1): string {
  if (n == null || Number.isNaN(n) || n < 0) return '—'
  if (n < 1024) return `${n} B`
  const scaled = (value: number, unit: string) =>
    `${value.toFixed(value >= 100 ? 0 : decimals)} ${unit}`
  if (n < 1024 ** 2) return scaled(n / 1024, 'KiB')
  if (n < 1024 ** 3) return scaled(n / 1024 ** 2, 'MiB')
  return scaled(n / 1024 ** 3, 'GiB')
}

export interface UploadProgressSnapshot {
  loaded: number
  total: number
  pct: number
}
