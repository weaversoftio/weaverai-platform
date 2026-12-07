/** Shared kebab/semver checks used by Form and Import JSON publish flows. */
export const KEBAB = /^[a-z][a-z0-9-]{0,62}$/
export const SEMVER = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/

export type PublishRoute = 'publish' | 'publish-external'

export interface PublishManifestPreview {
  name: string
  version: string
  kind: string
  transport: string
  image: string | null
  upstream_url: string | null
  envCount: number
  tags: string[]
}

export type PublishMcpPayload = {
  name: string
  version: string
  manifest: Record<string, unknown>
}

export type PublishMcpExternalPayload = {
  name: string
  version: string
  upstream_url: string
  upstream_secret_ref: string | null
  upstream_auth_header?: string | null
  manifest: Record<string, unknown>
}

export type ParsedPublishManifest =
  | {
      ok: true
      route: 'publish'
      payload: PublishMcpPayload
      preview: PublishManifestPreview
    }
  | {
      ok: true
      route: 'publish-external'
      payload: PublishMcpExternalPayload
      preview: PublishManifestPreview
    }
  | { ok: false; error: string }

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((v): v is string => typeof v === 'string')
}

function envCount(manifest: Record<string, unknown>): number {
  const env = manifest.env
  return Array.isArray(env) ? env.length : 0
}

/**
 * Parse + validate a publish-manifest JSON string (same shape as
 * POST /api/mcp/publish or /api/mcp/publish-external / curl -d @file).
 */
export function parsePublishManifestJson(text: string): ParsedPublishManifest {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch {
    return { ok: false, error: 'Invalid JSON.' }
  }

  if (!isPlainObject(raw)) {
    return { ok: false, error: 'Manifest must be a JSON object.' }
  }

  const name = asString(raw.name)?.trim() ?? ''
  if (!name) return { ok: false, error: 'Missing name.' }
  if (!KEBAB.test(name)) {
    return {
      ok: false,
      error: 'Name must be kebab-case (a-z, 0-9, -) and start with a letter.',
    }
  }

  const version = asString(raw.version)?.trim() ?? ''
  if (!version) return { ok: false, error: 'Missing version.' }
  if (!SEMVER.test(version)) {
    return { ok: false, error: 'Version must be semver (e.g. 0.1.0).' }
  }

  const manifestRaw = raw.manifest
  const manifest: Record<string, unknown> = isPlainObject(manifestRaw)
    ? { ...manifestRaw }
    : {}

  const topUpstream = asString(raw.upstream_url)?.trim() ?? ''
  const manifestUpstream = asString(manifest.upstream_url)?.trim() ?? ''
  const kindFromManifest = asString(manifest.kind)?.trim().toLowerCase() ?? ''

  const isExternal =
    kindFromManifest === 'external' ||
    Boolean(topUpstream) ||
    Boolean(manifestUpstream)

  if (isExternal) {
    const upstream_url = topUpstream || manifestUpstream
    if (!/^https?:\/\//.test(upstream_url)) {
      return {
        ok: false,
        error: 'Upstream URL must start with http(s)://',
      }
    }

    const secretRef =
      asString(raw.upstream_secret_ref)?.trim() ||
      asString(manifest.upstream_secret_ref)?.trim() ||
      null
    const authHeader = asString(raw.upstream_auth_header)?.trim() || null

    // Match backend _do_publish_external: default transport to sse when omitted.
    const transportRaw = asString(manifest.transport)?.trim().toLowerCase() ?? ''
    const transport = transportRaw || 'sse'
    if (transport !== 'http' && transport !== 'sse') {
      return { ok: false, error: 'transport must be http or sse.' }
    }

    const outManifest: Record<string, unknown> = {
      ...manifest,
      kind: 'external',
      transport,
    }

    const tags = asStringArray(outManifest.tags)
    const preview: PublishManifestPreview = {
      name,
      version,
      kind: 'external',
      transport,
      image: null,
      upstream_url,
      envCount: envCount(outManifest),
      tags,
    }

    const payload: PublishMcpExternalPayload = {
      name,
      version,
      upstream_url,
      upstream_secret_ref: secretRef,
      manifest: outManifest,
    }
    if (authHeader) payload.upstream_auth_header = authHeader

    return { ok: true, route: 'publish-external', payload, preview }
  }

  const kind = kindFromManifest
  if (kind !== 'http' && kind !== 'stdio') {
    return {
      ok: false,
      error: 'kind must be http, stdio, or external.',
    }
  }

  const transport = asString(manifest.transport)?.trim().toLowerCase() ?? ''
  if (transport !== 'http' && transport !== 'sse') {
    return { ok: false, error: 'transport must be http or sse.' }
  }

  const image = asString(manifest.image)?.trim() ?? ''
  if (!image) return { ok: false, error: 'Image is required.' }

  if (kind === 'stdio') {
    const command = manifest.command
    if (!Array.isArray(command) || command.length === 0) {
      return {
        ok: false,
        error: 'Command is required for stdio (non-empty array).',
      }
    }
    if (!command.every((c) => typeof c === 'string')) {
      return { ok: false, error: 'Command must be an array of strings.' }
    }
  }

  const tags = asStringArray(manifest.tags)
  const outManifest = { ...manifest, kind, transport }
  const preview: PublishManifestPreview = {
    name,
    version,
    kind,
    transport,
    image,
    upstream_url: null,
    envCount: envCount(outManifest),
    tags,
  }

  return {
    ok: true,
    route: 'publish',
    payload: { name, version, manifest: outManifest },
    preview,
  }
}
