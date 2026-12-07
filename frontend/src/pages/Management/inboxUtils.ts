export const PAGE_SIZE = 10

/** The API sends UTC timestamps without a zone; read them as UTC. */
export const parseUtc = (iso: string): Date =>
  new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`)

const pad = (n: number): string => String(n).padStart(2, '0')

/** dd/mm/yyyy in the viewer's local time. */
export const formatDate = (d: Date): string =>
  `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`

/** HH:mm in the viewer's local time. */
export const formatTime = (d: Date): string =>
  `${pad(d.getHours())}:${pad(d.getMinutes())}`

/** yyyy-mm-dd in local time, the format of <input type="date">. */
export const localDay = (d: Date): string =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`

/** True when the item's local day lies in [from, to]; empty bounds are open. */
export const inDateRange = (iso: string, from: string, to: string): boolean => {
  const day = localDay(parseUtc(iso))
  return (!from || day >= from) && (!to || day <= to)
}

export const pageCount = (total: number, size = PAGE_SIZE): number =>
  Math.max(1, Math.ceil(total / size))

export const pageSlice = <T>(rows: T[], page: number, size = PAGE_SIZE): T[] =>
  rows.slice((page - 1) * size, page * size)
