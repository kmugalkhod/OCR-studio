import { expect, test, type Page } from '@playwright/test'

import { loadCordSample, screenshot } from './helpers'

// 1x1 PNG the mock models have never seen (they answer with a schema-shaped sample).
const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

test.beforeEach(async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await loadCordSample(request, 6) // re-import returns the existing CORD dataset
})

async function openPlayground(page: Page) {
  await page.goto('/playground')
  await expect(page.getByRole('heading', { level: 2, name: 'Playground' })).toBeVisible()
  await expect(page.getByTestId('model-picker')).toBeVisible()
}

function result(page: Page, label: string | RegExp) {
  return page.getByRole('region', { name: typeof label === 'string' ? `Result from ${label}` : label })
}

test('a CORD test image gives JSON with a valid badge, latency and tokens', async ({ page }) => {
  await openPlayground(page)
  const claude = page.getByRole('radio', { name: /Claude/ })
  await claude.click()
  await expect(claude).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('button', { name: 'Use a CORD test image' }).click()
  await expect(page.getByTestId('ocr-source')).toContainText('/test/')
  const card = result(page, /Result from Claude/)
  await expect(card.getByText('Valid JSON')).toBeVisible()
  await expect(card.getByTestId('result-meta')).toContainText(/Latency [\d,]+ ms/)
  await expect(card.getByTestId('result-meta')).toContainText(/Tokens [\d,]+ in · [\d,]+ out/)
  await expect(card.getByRole('region', { name: /JSON from/ })).toContainText('"menu"')
  await expect(page.getByText(/valid JSON/).first()).toBeVisible() // toast
  await screenshot(page, 'playground-valid')

  // Switching to the base model runs it on the same document.
  // Exact label: trained runs are labelled "Run <id> (Qwen2-VL 2B (4-bit))" and must not match.
  await page.getByRole('radio', { name: 'Qwen2-VL 2B (4-bit)', exact: true }).click()
  await expect(result(page, 'Qwen2-VL 2B (4-bit)').getByText(/Valid JSON|Invalid JSON/)).toBeVisible()
})

test('compare runs three models side by side', async ({ page }) => {
  await openPlayground(page)
  await page.getByRole('switch', { name: 'Compare' }).click()
  const checked = page.getByTestId('model-picker').getByRole('checkbox', { checked: true })
  await expect(checked).toHaveCount(3)
  await page.getByRole('button', { name: 'Use a CORD test image' }).click()
  const grid = page.getByTestId('compare-grid')
  await expect(grid.getByTestId('ocr-result')).toHaveCount(3)
  for (const card of await grid.getByTestId('ocr-result').all()) {
    await expect(card.getByText(/Valid JSON|Invalid JSON/)).toBeVisible()
  }
  await expect(page.getByText(/^Compared 3 models$/)).toBeVisible() // one summary toast
  // A 4th model is refused with a reason.
  await expect(page.getByText(/Up to 3 models can be compared/).first()).toBeVisible()
  await screenshot(page, 'playground-compare')
})

test('unavailable models are disabled and say why', async ({ page }) => {
  await page.route('**/api/models', (route) =>
    route.fulfill({
      json: [
        { id: 'qwen2-vl-2b-4bit', label: 'Qwen2-VL 2B (4-bit)', kind: 'local', available: true, reason: null },
        {
          id: 'claude',
          label: 'Claude (baseline)',
          kind: 'api',
          available: false,
          reason: 'Claude baseline is disabled: set LLM_BASE_URL and LLM_API_KEY in .env',
        },
      ],
    }),
  )
  await openPlayground(page)
  const claude = page.getByRole('radio', { name: /Claude/ })
  await expect(claude).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText('Claude baseline is disabled: set LLM_BASE_URL and LLM_API_KEY in .env')).toBeVisible()
  await claude.click({ force: true })
  await expect(claude).toHaveAttribute('aria-checked', 'false')
})

test('an unparseable reply shows the raw text with an invalid badge', async ({ page }) => {
  const raw = 'Here is the extracted data:\n{menu: [{name: ICE AMERICANO, count: 2,'
  await page.route('**/api/ocr', (route) =>
    route.fulfill({
      json: {
        fields: null,
        raw,
        valid: false,
        errors: ['Output is not a JSON object'],
        repaired: false,
        latency_ms: 2961,
        tokens: { input: 1206, output: 64, total: 1270 },
        model: 'base',
        cost_usd: null,
        page: null,
        schema_source: 'default',
      },
    }),
  )
  await openPlayground(page)
  await page.locator('input[type=file]').setInputFiles({ name: 'scan.png', mimeType: 'image/png', buffer: TINY_PNG })
  const card = page.getByTestId('ocr-result')
  await expect(card.getByText('Invalid JSON')).toBeVisible()
  await expect(card.getByRole('alert')).toContainText('Could not parse JSON after repair')
  await expect(card.getByRole('region', { name: /Raw output/ })).toContainText('ICE AMERICANO')
  await expect(card.getByTestId('result-meta')).toContainText('2,961 ms')
  await expect(card.getByTestId('result-meta')).toContainText('1,206 in · 64 out')
  await screenshot(page, 'playground-invalid')
})

test('a failed call shows the reason with retry and a toast', async ({ page }) => {
  let calls = 0
  await page.route('**/api/ocr', (route) => {
    calls += 1
    return route.fulfill({
      status: 503,
      json: { detail: 'Could not fetch mlx-community/Qwen2-VL-2B-Instruct-4bit (network unreachable)' },
    })
  })
  await openPlayground(page)
  await page.locator('input[type=file]').setInputFiles({ name: 'scan.png', mimeType: 'image/png', buffer: TINY_PNG })
  const card = page.getByTestId('ocr-result')
  await expect(card.getByRole('heading', { name: 'Model unavailable' })).toBeVisible()
  await expect(card).toContainText('network unreachable')
  await expect(page.getByText(/Model unavailable/).last()).toBeVisible()
  await card.getByRole('button', { name: 'Retry' }).click()
  await expect.poll(() => calls).toBe(2)
})

test('an uploaded file runs against the real API and Replace starts over', async ({ page }) => {
  await openPlayground(page)
  await expect(page.getByText('JSON appears here')).toBeVisible()
  await page.locator('input[type=file]').setInputFiles({ name: 'scan.png', mimeType: 'image/png', buffer: TINY_PNG })
  await expect(page.getByTestId('ocr-source')).toContainText('scan.png')
  await expect(page.getByTestId('ocr-result').getByText(/Valid JSON|Invalid JSON/)).toBeVisible()
  await page.getByRole('button', { name: 'Replace' }).click()
  await expect(page.getByRole('button', { name: 'Choose an image or PDF, or drag one here' })).toBeVisible()
})

test('on a phone, compare stacks the results and toasts clear the tab bar', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await openPlayground(page)
  await page.getByRole('switch', { name: 'Compare' }).click()
  await page.getByRole('button', { name: 'Use a CORD test image' }).click()
  const cards = page.getByTestId('compare-grid').getByTestId('ocr-result')
  await expect(cards).toHaveCount(3)
  const boxes = await Promise.all((await cards.all()).map((c) => c.boundingBox()))
  expect(new Set(boxes.map((b) => Math.round(b?.x ?? -1))).size).toBe(1) // one column
  const toast = page.locator('[data-sonner-toast]').filter({ hasText: 'Compared 3 models' })
  await expect(toast).toBeVisible()
  const tabBar = page.getByRole('navigation', { name: 'Sections' })
  const [toastBox, barBox] = [await toast.boundingBox(), await tabBar.boundingBox()]
  expect((toastBox?.y ?? 0) + (toastBox?.height ?? 0)).toBeLessThanOrEqual(barBox?.y ?? 0)
  await screenshot(page, 'playground-compare-mobile')
})
