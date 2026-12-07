/// <reference types="vitest/config" />
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const rootDir = path.dirname(fileURLToPath(import.meta.url))

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '') // loads all envs (including non-VITE_)

  const backendUrl =
    env.VITE_BACKEND_URL ||
    (mode === 'production' ? 'http://backend:9000' : 'http://localhost:9000')

  const allowedHosts = (env.VITE_ALLOWED_HOSTS || '')
    .split(',')
    .map((h) => h.trim())
    .filter(Boolean)

  const resolvedAllowedHosts =
    allowedHosts.length > 0 && !allowedHosts.includes('*') ? allowedHosts : true

  const httpsConfig = (() => {
    const certPath = env.VITE_HTTPS_CERT || '/app/selfsigned.crt'
    const keyPath = env.VITE_HTTPS_KEY || '/app/selfsigned.key'
    if (fs.existsSync(certPath) && fs.existsSync(keyPath)) {
      return { cert: fs.readFileSync(certPath), key: fs.readFileSync(keyPath) }
    }
    return undefined
  })()

  return {
    plugins: [react()],
    resolve: {
      alias: {
        '@': path.resolve(rootDir, 'src'),
      },
    },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: './vitest.setup.ts',
      css: false,
    },
    server: {
      host: true,           // same idea as 0.0.0.0
      port: 5173,
      https: httpsConfig,
      allowedHosts: resolvedAllowedHosts,
      proxy: {
        '/api': {
          target: backendUrl,
          changeOrigin: true,
          // Match model gallery direct archive uploads (up to ~100 GiB, long-running).
          timeout: 6 * 3600 * 1000,
          proxyTimeout: 6 * 3600 * 1000,
        },
      },
    },

    preview: {
      https: httpsConfig,
      allowedHosts: resolvedAllowedHosts,
      // Production CMD is `vite preview`; mirror server.proxy so /api gallery
      // uploads are not killed by the default ~60s proxy timeout when the UI
      // uses same-origin /api (VITE_API_URL empty).
      proxy: {
        '/api': {
          target: backendUrl,
          changeOrigin: true,
          timeout: 6 * 3600 * 1000,
          proxyTimeout: 6 * 3600 * 1000,
        },
      },
    },
  }
})
