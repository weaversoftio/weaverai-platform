import { describe, expect, it } from 'vitest'
import { parsePublishManifestJson } from './publishManifest'

describe('parsePublishManifestJson', () => {
  it('accepts an http manifest with env', () => {
    const text = JSON.stringify({
      name: 'inventory',
      version: '0.1.0',
      manifest: {
        kind: 'http',
        transport: 'http',
        image: 'weaverai-registry.local/weaverai/inventory-mcp:0.1.1',
        tools_introspect: true,
        allowed_roles: ['admin'],
        tags: ['inventory', 'example'],
        env: [
          { name: 'MCP_HTTP_PORT', value: '8080' },
          {
            name: 'INVENTORY_API_URL',
            valueFrom: {
              secretKeyRef: {
                name: 'inventory-mcp-secrets',
                key: 'INVENTORY_API_URL',
              },
            },
          },
        ],
      },
    })

    const result = parsePublishManifestJson(text)
    expect(result.ok).toBe(true)
    if (!result.ok) return

    expect(result.route).toBe('publish')
    expect(result.preview).toMatchObject({
      name: 'inventory',
      version: '0.1.0',
      kind: 'http',
      transport: 'http',
      image: 'weaverai-registry.local/weaverai/inventory-mcp:0.1.1',
      upstream_url: null,
      envCount: 2,
      tags: ['inventory', 'example'],
    })
    if (result.route !== 'publish') return
    expect(result.payload.manifest.env).toHaveLength(2)
    expect(result.payload.manifest.allowed_roles).toEqual(['admin'])
  })

  it('accepts stdio with command array', () => {
    const text = JSON.stringify({
      name: 'my-stdio',
      version: '1.2.3',
      manifest: {
        kind: 'stdio',
        transport: 'http',
        image: 'ghcr.io/org/tool:1',
        command: ['python', '-m', 'my_mcp'],
        tags: ['demo'],
      },
    })

    const result = parsePublishManifestJson(text)
    expect(result.ok).toBe(true)
    if (!result.ok || result.route !== 'publish') return
    expect(result.preview.kind).toBe('stdio')
    expect(result.payload.manifest.command).toEqual(['python', '-m', 'my_mcp'])
  })

  it('accepts external with top-level upstream_url', () => {
    const text = JSON.stringify({
      name: 'example',
      version: '0.1.0',
      upstream_url: 'https://mcp.example/echo',
      upstream_secret_ref: null,
      manifest: {
        kind: 'external',
        transport: 'http',
        tags: [],
        public: true,
      },
    })

    const result = parsePublishManifestJson(text)
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.route).toBe('publish-external')
    if (result.route !== 'publish-external') return
    expect(result.payload.upstream_url).toBe('https://mcp.example/echo')
    expect(result.payload.upstream_secret_ref).toBeNull()
    expect(result.preview.kind).toBe('external')
    expect(result.preview.upstream_url).toBe('https://mcp.example/echo')
    expect(result.preview.image).toBeNull()
  })

  it('defaults external transport to sse when omitted', () => {
    const result = parsePublishManifestJson(
      JSON.stringify({
        name: 'echo',
        version: '0.1.0',
        upstream_url: 'https://mcp.example/echo',
        manifest: { kind: 'external' },
      }),
    )
    expect(result.ok).toBe(true)
    if (!result.ok || result.route !== 'publish-external') return
    expect(result.preview.transport).toBe('sse')
    expect(result.payload.manifest.transport).toBe('sse')
  })

  it('rejects http/stdio missing transport', () => {
    const result = parsePublishManifestJson(
      JSON.stringify({
        name: 'no-transport',
        version: '0.1.0',
        manifest: { kind: 'http', image: 'x:1' },
      }),
    )
    expect(result.ok).toBe(false)
    if (result.ok) return
    expect(result.error).toMatch(/transport/i)
  })

  it('rejects stdio without command', () => {
    const result = parsePublishManifestJson(
      JSON.stringify({
        name: 'no-cmd',
        version: '0.1.0',
        manifest: { kind: 'stdio', transport: 'http', image: 'x:1' },
      }),
    )
    expect(result.ok).toBe(false)
    if (result.ok) return
    expect(result.error).toMatch(/command/i)
  })

  it('rejects invalid JSON', () => {
    const result = parsePublishManifestJson('{not-json')
    expect(result).toEqual({ ok: false, error: 'Invalid JSON.' })
  })

  it('rejects missing name', () => {
    const result = parsePublishManifestJson(
      JSON.stringify({
        version: '0.1.0',
        manifest: { kind: 'http', transport: 'http', image: 'x:1' },
      }),
    )
    expect(result.ok).toBe(false)
    if (result.ok) return
    expect(result.error).toMatch(/name/i)
  })

  it('rejects bad kind', () => {
    const result = parsePublishManifestJson(
      JSON.stringify({
        name: 'bad-kind',
        version: '0.1.0',
        manifest: { kind: 'custom-built', transport: 'http', image: 'x:1' },
      }),
    )
    expect(result.ok).toBe(false)
    if (result.ok) return
    expect(result.error).toMatch(/kind/i)
  })
})
