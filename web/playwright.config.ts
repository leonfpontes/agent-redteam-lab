import { defineConfig, devices } from '@playwright/test'

// e2e on the built demo (vite preview). The port comes from E2E_PORT, always a fresh server with
// strictPort: never another person's server or an old build.
const PORT = Number(process.env.E2E_PORT) || 4480
const BASE = `http://127.0.0.1:${PORT}`

export default defineConfig({
  testDir: 'e2e',
  testMatch: '**/*.e2e.ts',
  timeout: 60_000,
  fullyParallel: true,
  reporter: [['list']],
  use: { baseURL: BASE },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { ...devices['Pixel 7'] } },
  ],
  webServer: {
    // The example files, always: the checks name example cases and must not move with each new round.
    // DEMO_API=local: Live calls /v1 on the preview, which each test answers with page.route.
    command: `DEMO_DATA=example DEMO_API=local pnpm build &&pnpm exec vite preview --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: BASE,
    timeout: 120_000,
    reuseExistingServer: false,
  },
})
