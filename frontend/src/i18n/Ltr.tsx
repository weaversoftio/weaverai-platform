import type { ReactNode } from 'react'

/** Emails, numbers, URLs and code stay left-to-right inside right-to-left text. */
export default function Ltr({ children }: { children: ReactNode }) {
  return <bdi dir="ltr">{children}</bdi>
}
