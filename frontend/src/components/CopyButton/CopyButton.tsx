import { useEffect, useRef, useState } from 'react'
import './CopyButton.css'

export interface CopyButtonProps {
  /** The exact text placed on the clipboard. */
  text: string
  /** Idle label. Defaults to "Copy"; the copied state always reads "Copied ✓". */
  label?: string
  /** Extra classes appended to `copy-button`. */
  className?: string
}

/**
 * The one clipboard button. Lifted from `pages/Categories/Mcp/McpEntryDetail`
 * (same `copy-button` / `copy-button.copied` classes, same 1.5s flash) so the
 * dump panel, the MCP detail page and anything after them stay identical.
 */
export default function CopyButton({
  text,
  label,
  className,
}: CopyButtonProps): JSX.Element {
  const [copied, setCopied] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  const handleCopy = async () => {
    try {
      await navigator.clipboard?.writeText(text)
    } catch {
      // Insecure context or a denied permission: the button still acknowledges
      // the click rather than looking dead, and nothing here is load-bearing.
    }
    setCopied(true)
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setCopied(false), 1500)
  }

  return (
    <button
      type="button"
      className={`copy-button${copied ? ' copied' : ''}${
        className ? ` ${className}` : ''
      }`}
      onClick={handleCopy}
    >
      {copied ? 'Copied ✓' : label || 'Copy'}
    </button>
  )
}
