import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

/*
 * AC-15: the definition-of-done flow in one test, against MOCK_MODELS=1 (see playwright.config.ts).
 * Load the CORD sample → Playground OCR gives JSON → evaluate base + Claude on CORD → leaderboard and per-field
 * chart → export report.md → start a training run and watch the loss chart update. Screenshots go to
 * e2e/artifacts/dod-*.png.
 */
const CORD_LIMIT = 20

test('definition of done: CORD → Playground → Evaluate → Export → Train', async ({ page }) => {
  test.setTimeout(240_000)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  // Keep the import small: rewrite the sample request's limit, as datasets.spec.ts does.
  await page.route('**/api/datasets/sample/cord*', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('limit', String(CORD_LIMIT))
    return route.continue({ url: url.toString() })
  })

  // 1. Load the CORD sample.
  await page.goto('/datasets')
  await expect(page.getByRole('heading', { level: 2, name: 'Datasets' })).toBeVisible()
  await page.getByRole('button', { name: 'Load CORD sample' }).first().click()
  await expect(page.getByText(/CORD sample (loaded|is already loaded)/)).toBeVisible({ timeout: 60_000 })
  const cordCard = page.getByRole('link', { name: /^Dataset CORD-v2 sample/ })
  await expect(cordCard).toBeVisible()
  await screenshot(page, 'dod-1-datasets')

  // 2. Playground: OCR a CORD test image and see JSON.
  await page.goto('/playground')
  await expect(page.getByRole('heading', { level: 2, name: 'Playground' })).toBeVisible()
  const claude = page.getByRole('radio', { name: /Claude/ })
  await claude.click()
  await expect(claude).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('button', { name: 'Use a CORD test image' }).click()
  const card = page.getByRole('region', { name: /Result from Claude/ })
  await expect(card.getByText(/Valid JSON|Invalid JSON/)).toBeVisible({ timeout: 30_000 })
  await expect(card.getByRole('region', { name: /JSON from/ })).toContainText('"menu"')
  await screenshot(page, 'dod-2-playground')

  // 3. Evaluate base + Claude on the CORD test split.
  await page.goto('/evaluate')
  await page.getByLabel('Dataset · test split').click()
  await page.getByRole('option', { name: /^CORD-v2 sample/ }).click()
  const picker = page.getByTestId('model-picker')
  await expect(picker.getByRole('checkbox', { checked: true })).toHaveCount(2) // tier base model + Claude
  await expect(picker.getByRole('checkbox', { name: /Claude/ })).toHaveAttribute('aria-checked', 'true')
  const created = page.waitForResponse((r) => r.url().endsWith('/api/evals') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Run evaluation' }).click()
  const createdRes = await created
  expect(createdRes.status(), await createdRes.text()).toBe(201)
  const { eval_id: evalId } = (await createdRes.json()) as { eval_id: string }

  // 4. Leaderboard and per-field chart.
  await expect(page.getByRole('heading', { name: 'Leaderboard' })).toBeVisible({ timeout: 90_000 })
  const table = page.getByRole('table').filter({ hasText: 'Micro-F1' })
  await expect(table.getByRole('row')).toHaveCount(3) // header + base + Claude
  await expect(page.getByRole('img', { name: /^F1 per field\./ })).toBeVisible()
  await expect(page.locator('.recharts-bar-rectangle').first()).toBeVisible()
  await screenshot(page, 'dod-3-evaluate')

  // 5. Export downloads report.md.
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Export report.md' }).click(),
  ])
  expect(download.suggestedFilename()).toMatch(/report\.md$/)
  const stream = await download.createReadStream()
  const report = await new Promise<string>((resolve) => {
    let out = ''
    stream.on('data', (c) => (out += c))
    stream.on('end', () => resolve(out))
  })
  expect(report).toContain(`# Evaluation ${evalId}`)
  expect(report).toContain('## Leaderboard')

  // 6. Start a training run on CORD and watch the loss chart update.
  await page.goto('/train')
  await expect(page.getByRole('heading', { level: 2, name: 'Train' })).toBeVisible()
  await expect(page.getByTestId('tier-card')).toBeVisible()
  await page.getByLabel('Epochs').fill('1')
  await page.getByRole('button', { name: 'Start training' }).click()
  await expect(page.getByText(/^Run \w+ (started|queued)$/)).toBeVisible()
  const live = page.getByTestId('live-run')
  const loss = live.getByRole('img', { name: /train loss \d/ })
  await expect(loss).toBeVisible({ timeout: 60_000 })
  const first = await loss.getAttribute('aria-label')
  await expect.poll(() => loss.getAttribute('aria-label'), { timeout: 30_000 }).not.toBe(first)
  await screenshot(page, 'dod-4-train-live')
  await expect(live.getByText('Done', { exact: true })).toBeVisible({ timeout: 60_000 })
  await screenshot(page, 'dod-5-train-done')
})
