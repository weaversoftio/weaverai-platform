import React from 'react'

/**
 * Minimal markdown renderer for SKILL.md.
 *
 * Deliberately dependency-free and deliberately builds React elements rather
 * than HTML strings: skill content comes from arbitrary git repos and uploads,
 * so there is no `dangerouslySetInnerHTML` anywhere here and raw HTML in the
 * source is rendered as literal text. That makes XSS structurally impossible
 * rather than a matter of configuring a parser correctly.
 *
 * Covers what a SKILL.md actually uses: headings, fenced code, lists, tables,
 * blockquotes, rules, and inline bold/italic/code/links. Anything else falls
 * through as plain text, which is a fine outcome for a docs format.
 */

const SAFE_LINK = /^(https?:\/\/|mailto:|#|\/)/i

function isSafeHref(href: string): boolean {
  return SAFE_LINK.test(href.trim())
}

/** Inline: `code`, **bold**, *italic*, [text](url), ![alt](src). */
function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const out: React.ReactNode[] = []
  // Order matters: code first so ** inside a code span is not treated as bold.
  const pattern =
    /(`[^`]+`)|(!\[([^\]]*)\]\(([^)\s]+)[^)]*\))|(\[([^\]]+)\]\(([^)\s]+)[^)]*\))|(\*\*[^*]+\*\*)|(\*[^*]+\*)|(_[^_]+_)/g

  let last = 0
  let match: RegExpExecArray | null
  let i = 0

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) out.push(text.slice(last, match.index))
    const key = `${keyPrefix}-i${i++}`
    const [full] = match

    if (match[1]) {
      out.push(<code key={key}>{full.slice(1, -1)}</code>)
    } else if (match[2]) {
      // Images are never fetched — a skill doc must not be able to make the
      // browser hit a remote host. Show the filename instead.
      out.push(
        <span key={key} className="skills-md-img-chip" title={match[4]}>
          🖼 {match[3] || match[4]}
        </span>,
      )
    } else if (match[5]) {
      const href = match[7]
      out.push(
        isSafeHref(href) ? (
          <a key={key} href={href} target="_blank" rel="noreferrer noopener">
            {match[6]}
          </a>
        ) : (
          <span key={key}>{match[6]}</span>
        ),
      )
    } else if (match[8]) {
      out.push(<strong key={key}>{full.slice(2, -2)}</strong>)
    } else if (match[9] || match[10]) {
      out.push(<em key={key}>{full.slice(1, -1)}</em>)
    }
    last = match.index + full.length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

function renderTableRow(line: string): string[] {
  return line
    .replace(/^\||\|$/g, '')
    .split('|')
    .map((c) => c.trim())
}

const isTableDivider = (line: string) => /^\|?[\s:|-]+\|[\s:|-]*$/.test(line) && line.includes('-')

export default function SkillMarkdown({ source }: { source: string }) {
  const lines = (source || '').replace(/\r\n/g, '\n').split('\n')
  const blocks: React.ReactNode[] = []
  let i = 0
  let key = 0

  const push = (node: React.ReactNode) => blocks.push(node)

  while (i < lines.length) {
    const line = lines[i]

    // Fenced code
    if (/^\s*```/.test(line)) {
      const fence = line.trim().slice(3).trim()
      const body: string[] = []
      i++
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++])
      i++ // closing fence
      push(
        <pre key={`b${key++}`}>
          <code className={fence ? `language-${fence}` : undefined}>{body.join('\n')}</code>
        </pre>,
      )
      continue
    }

    if (!line.trim()) {
      i++
      continue
    }

    // Heading
    const heading = /^(#{1,6})\s+(.*)$/.exec(line)
    if (heading) {
      const level = Math.min(heading[1].length, 3)
      const Tag = (`h${level}` as unknown) as keyof JSX.IntrinsicElements
      push(<Tag key={`b${key++}`}>{renderInline(heading[2], `h${key}`)}</Tag>)
      i++
      continue
    }

    // Horizontal rule
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      push(<hr key={`b${key++}`} />)
      i++
      continue
    }

    // Table
    if (line.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const header = renderTableRow(line)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(renderTableRow(lines[i++]))
      }
      push(
        <table key={`b${key++}`}>
          <thead>
            <tr>
              {header.map((c, n) => (
                <th key={n}>{renderInline(c, `th${key}-${n}`)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={r}>
                {row.map((c, n) => (
                  <td key={n}>{renderInline(c, `td${key}-${r}-${n}`)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      )
      continue
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const body: string[] = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        body.push(lines[i++].replace(/^\s*>\s?/, ''))
      }
      push(
        <blockquote key={`b${key++}`}>{renderInline(body.join(' '), `q${key}`)}</blockquote>,
      )
      continue
    }

    // Lists (flat — nesting is rare in SKILL.md and renders acceptably flat)
    const bullet = /^\s*[-*+]\s+/
    const ordered = /^\s*\d+[.)]\s+/
    if (bullet.test(line) || ordered.test(line)) {
      const isOrdered = ordered.test(line)
      const re = isOrdered ? ordered : bullet
      const items: string[] = []
      while (i < lines.length && re.test(lines[i])) {
        items.push(lines[i++].replace(re, ''))
      }
      const ListTag = isOrdered ? 'ol' : 'ul'
      push(
        <ListTag key={`b${key++}`}>
          {items.map((item, n) => (
            <li key={n}>{renderInline(item, `li${key}-${n}`)}</li>
          ))}
        </ListTag>,
      )
      continue
    }

    // Paragraph: consume until a blank line or the start of another block
    const para: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*```/.test(lines[i]) &&
      !/^(#{1,6})\s+/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !bullet.test(lines[i]) &&
      !ordered.test(lines[i])
    ) {
      para.push(lines[i++])
    }
    push(<p key={`b${key++}`}>{renderInline(para.join(' '), `p${key}`)}</p>)
  }

  return <div className="skills-md">{blocks}</div>
}
