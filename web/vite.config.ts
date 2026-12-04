import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

import { apiUrlRequired, suiteData } from './build-plugins.ts'

// Every server listens on 127.0.0.1 on one port only: PORT picks it, and a busy port is an error
// (strictPort), never the next port. Several people run servers on the same machine.
const port = Number(process.env.PORT ?? 5180)
const server = { host: '127.0.0.1', port, strictPort: true }

// The API behind /v1 in dev. A hosted one (Cloud Run) routes by host name and serves its TLS
// certificate by it too, so the proxy must send the API's own host: with 127.0.0.1 it got a
// fallback certificate ("self-signed") and then a 404. A local API keeps the request as it came.
const apiTarget = process.env.REDTEAM_API ?? 'http://127.0.0.1:8787'
const apiIsLocal = /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?\/?$/.test(apiTarget)

export default defineConfig({
  plugins: [react(), tailwindcss(), suiteData(), apiUrlRequired()],
  // Live mode calls the API (redteam-lab serve, or Cloud Run). In dev, /v1 goes to a local API on
  // REDTEAM_API; the build reads VITE_API_URL and fails without it (DEMO_API=local: a local build).
  server: {
    ...server,
    proxy: { '/v1': { target: apiTarget, changeOrigin: !apiIsLocal } },
  },
  preview: { ...server, port: Number(process.env.PORT ?? 4180) },
  build: {
    rollupOptions: {
      onwarn(warning, warn) {
        // shadcn files start with "use client" (for Next.js); this app doesn't need it.
        if (warning.code === 'MODULE_LEVEL_DIRECTIVE') return
        warn(warning)
      },
    },
  },
  // Screen tests render whole pages (and run axe): a loaded machine can take seconds.
  test: {
    environment: 'jsdom',
    setupFiles: ['src/test/setup.ts'],
    testTimeout: 20_000,
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
