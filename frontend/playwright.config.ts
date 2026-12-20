import { copyFileSync, existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const here = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(here, '..')
const PORT = Number(process.env.E2E_PORT ?? 8611) // override when several worktrees run e2e at once
const baseURL = `http://127.0.0.1:${PORT}`

/**
 * Run the app on a throwaway data dir: copy config.yaml into a temp folder (its relative `data/...` paths resolve
 * there) and pin the CORD sample path back to the repo copy (or CORD_LOCAL_DIR). Done once in the main process and shared with
 * workers through the environment.
 */
function tempConfig(): string {
  if (process.env.OCR_STUDIO_E2E_CONFIG) return process.env.OCR_STUDIO_E2E_CONFIG
  const dir = mkdtempSync(path.join(tmpdir(), 'ocr-studio-e2e-'))
  const target = path.join(dir, 'config.yaml')
  const source = path.join(repoRoot, 'config.yaml')
  if (existsSync(source)) {
    const cordLocal = process.env.CORD_LOCAL_DIR ?? path.join(repoRoot, 'dataset', 'cord-v2', 'data')
    // Mock training runs ~5 s (40 steps x 120 ms) so specs can watch the live view and cancel a run.
    const steps = process.env.E2E_MOCK_STEPS ?? '40'
    const delay = process.env.E2E_MOCK_STEP_DELAY_MS ?? '120'
    const text = readFileSync(source, 'utf8')
      .replace(/^(\s*cord_local:).*$/m, `$1 ${JSON.stringify(cordLocal)}`)
      .replace(/^(\s*step_delay_ms:).*$/m, `$1 ${delay}`)
      .replace(/^(\s*steps:).*$/m, `$1 ${steps}`)
    writeFileSync(target, text)
  } else {
    copyFileSync(source, target) // surfaces a clear ENOENT when config.yaml is missing
  }
  process.env.OCR_STUDIO_E2E_CONFIG = target
  return target
}

const venvPython = path.join(repoRoot, '.venv', 'bin', 'python')
const python = existsSync(venvPython) ? venvPython : 'python3'

export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results',
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `MOCK_MODELS=1 "${python}" run.py --port ${PORT}`,
    cwd: repoRoot,
    url: `${baseURL}/api/health`,
    env: { MOCK_MODELS: '1', OCR_STUDIO_CONFIG: tempConfig() },
    reuseExistingServer: false,
    timeout: 120_000,
  },
})
