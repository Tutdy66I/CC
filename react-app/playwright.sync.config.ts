import { defineConfig } from '@playwright/test'

const port = Number(process.env.SIGNALLAB_SYNC_PORT ?? 4178)
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error('Invalid SIGNALLAB_SYNC_PORT')
}
const baseURL = `http://127.0.0.1:${port}`

export default defineConfig({
  testDir: './e2e-sync',
  outputDir: 'test-results/sync',
  forbidOnly: true,
  workers: 1,
  retries: 0,
  timeout: 30000,
  reporter: [
    ['list'],
    ['json', { outputFile: 'test-results/sync-report.json' }],
  ],
  use: {
    baseURL,
    browserName: 'chromium',
    channel: 'msedge',
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `node node_modules/vite/bin/vite.js --host 127.0.0.1 --port ${port} --strictPort`,
    url: baseURL,
    reuseExistingServer: false,
    timeout: 30000,
    env: {
      DEPLOY_BASE_PATH: '/',
      AI_API_KEY: '',
      AI_BASE_URL: '',
      AI_MODEL: '',
      DEEPSEEK_API_KEY: '',
      VITE_EXPERIMENT_SYNC: 'false',
      VITE_SUPABASE_URL: '',
      VITE_SUPABASE_PUBLISHABLE_KEY: '',
    },
  },
})
