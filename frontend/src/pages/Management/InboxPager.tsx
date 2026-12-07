import { pageCount, PAGE_SIZE } from './inboxUtils'

type Props = {
  total: number
  page: number
  onPage: (page: number) => void
  label: string
}

/** "1–10 of 23" with Previous / Next; renders nothing when everything fits one page. */
const InboxPager = ({ total, page, onPage, label }: Props) => {
  const pages = pageCount(total)
  if (total <= PAGE_SIZE) return null
  const first = (page - 1) * PAGE_SIZE + 1
  const last = Math.min(total, page * PAGE_SIZE)
  return (
    <nav className="inbox-pager" aria-label={`${label} pages`}>
      <span className="inbox-pager-info">
        {first}–{last} of {total}
      </span>
      <button
        type="button"
        className="inbox-pager-btn"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        Previous
      </button>
      <span className="inbox-pager-info">
        Page {page} of {pages}
      </span>
      <button
        type="button"
        className="inbox-pager-btn"
        disabled={page >= pages}
        onClick={() => onPage(page + 1)}
      >
        Next
      </button>
    </nav>
  )
}

export default InboxPager
