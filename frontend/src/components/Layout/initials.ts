/** "Alice Smith" -> "AS"; a single word ("admin") -> its first two letters. */
export function initialsOf(name: string): string {
  const parts = name.split(/[^\p{L}\p{N}]+/u).filter(Boolean)
  if (parts.length === 0) return '?'
  const letters =
    parts.length === 1
      ? Array.from(parts[0]).slice(0, 2)
      : [Array.from(parts[0])[0], Array.from(parts[1])[0]]
  return letters.join('').toUpperCase()
}
