import { spawn } from 'node:child_process'
import { readFile, rm } from 'node:fs/promises'
import { createServer } from 'node:net'

const probe = createServer()
await new Promise((resolve, reject) => {
  probe.once('error', reject)
  probe.listen(0, '127.0.0.1', resolve)
})
const { port } = probe.address()
await new Promise((resolve, reject) => {
  probe.close((error) => (error ? reject(error) : resolve()))
})

const reportPath = 'test-results/sync-report.json'
await rm(reportPath, { force: true })
console.log(`Edge sync test server: http://127.0.0.1:${port}`)
const child = spawn(
  process.execPath,
  [
    'node_modules/@playwright/test/cli.js',
    'test',
    '--config=playwright.sync.config.ts',
  ],
  {
    stdio: 'inherit',
    env: { ...process.env, SIGNALLAB_SYNC_PORT: String(port) },
  },
)
const outcome = await new Promise((resolve, reject) => {
  child.once('error', reject)
  child.once('close', (code) => resolve(code))
})
if (outcome !== 0) {
  process.exitCode = outcome ?? 1
} else {
  const { stats } = JSON.parse(await readFile(reportPath, 'utf8'))
  if (
    stats.expected !== 3 ||
    stats.skipped !== 0 ||
    stats.unexpected !== 0 ||
    stats.flaky !== 0
  ) {
    throw new Error(
      `Expected all 3 Edge sync tests to pass: ${JSON.stringify(stats)}`,
    )
  }
  console.log('Edge sync gate: 3/3 passed, no skips or retries')
}
