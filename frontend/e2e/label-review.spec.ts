import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

import { screenshot, waitForStatus } from './helpers'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const venvPython = path.join(repoRoot, '.venv', 'bin', 'python')
const python = existsSync(venvPython) ? venvPython : 'python3'

/** An images-only zip (no labels.jsonl) with n distinct PNGs, from the backend test fixtures. */
function imagesOnlyZip(n: number): Buffer {
  const file = path.join(mkdtempSync(path.join(tmpdir(), 'ocr-e2e-review-')), 'scans.zip')
  const script = [
    'from pathlib import Path',
    'from fixtures.zipfactory import make_zip, png_bytes',
    `files = {f"images/scan_{i:03d}.png": png_bytes(((i * 37) % 256, (i * 11) % 256, 140), (6, 8)) for i in range(${n})}`,
    `make_zip(files, Path(${JSON.stringify(file)}))`,
  ].join('\n')
  execFileSync(python, ['-c', script], {
    cwd: path.join(repoRoot, 'backend', 'tests'),
    env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'backend') },
  })
  return readFileSync(file)
}

async function uploadImagesOnly(request: APIRequestContext, name: string, n: number): Promise<string> {
  const res = await request.post('/api/datasets', {
    multipart: { name, zip: { name: 'scans.zip', mimeType: 'application/zip', buffer: imagesOnlyZip(n) } },
  })
  expect(res.ok(), await res.text()).toBeTruthy()
  return ((await res.json()) as { dataset: { id: string } }).dataset.id
}

async function openReview(page: Page, datasetId: string, width = 1280): Promise<void> {
  await page.setViewportSize({ width, height: width < 700 ? 844 : 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.addInitScript((id) => localStorage.setItem('ocr-studio-review-dataset', id), datasetId)
  await page.goto('/review')
  await expect(page.getByRole('heading', { level: 2, name: 'Label Review' })).toBeVisible()
}

test('auto-label from the panel, then review the test split with the keyboard only', async ({ page, request }) => {
  const datasetId = await uploadImagesOnly(request, `scans-${Date.now()}`, 6)
  await openReview(page, datasetId)
  await expect(page.getByRole('heading', { name: /has no labels yet$/ })).toBeVisible()

  // Step 1: suggest, then save the schema.
  await page.getByRole('button', { name: 'Suggest schema' }).click()
  const schema = page.getByLabel('Template (JSON)')
  await expect(schema).toHaveValue(/"menu"/)
  await page.getByRole('button', { name: 'Save schema' }).click()
  await expect(page.getByText(/^Saved · \d+ fields$/)).toBeVisible()

  // Step 2: estimate and confirm.
  await page.getByRole('button', { name: 'Estimate 6 rows' }).click()
  await expect(page.getByText('Docs to label')).toBeVisible()
  await expect(page.getByText('6 images will be sent to Claude through your LiteLLM proxy.')).toBeVisible()
  await screenshot(page, 'review-estimate')
  await page.getByRole('button', { name: /^Start auto-label · \$/ }).click()

  // Step 3: live progress and cost until done.
  await expect(page.getByText('Labelled 6 of 6')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('progressbar', { name: 'Auto-label progress' })).toHaveAttribute('aria-valuenow', '100')
  await expect(page.getByText(/^\$\d+\.\d{2}/).first()).toBeVisible()

  // Review: the queue puts flagged rows first, highlighted with a written reason.
  const queue = (await (await request.get(`/api/datasets/${datasetId}/review-queue?split=test`)).json()) as {
    items: { image: string; flagged: number }[]
  }
  expect(queue.items).toHaveLength(6)
  await expect(page.getByText(/^Row 1 of 6/)).toBeVisible()
  await expect(page.getByText(queue.items[0].image, { exact: true })).toBeVisible()
  if (queue.items[0].flagged > 0) {
    await expect(page.locator('[data-flagged]').first()).toBeVisible()
    await expect(page.getByText(/disagreed on this value/).first()).toBeVisible()
    await expect(page.getByText(/flagged fields?$/)).toBeVisible()
  }
  await screenshot(page, 'review-row')

  // Arrows move between rows.
  await page.locator('body').click({ position: { x: 5, y: 5 } })
  await page.keyboard.press('ArrowRight')
  await expect(page.getByText(/^Row 2 of 6/)).toBeVisible()
  await page.keyboard.press('ArrowLeft')
  await expect(page.getByText(/^Row 1 of 6/)).toBeVisible()

  // E edits (first field focused), typing changes it, Enter saves as human and moves on.
  await page.keyboard.press('e')
  await expect(page.getByRole('button', { name: /Stop editing/ })).toBeVisible()
  const firstInput = page.getByRole('form').locator('input').first()
  await expect(firstInput).toBeFocused()
  await page.keyboard.press('End')
  await page.keyboard.type('X')
  await page.keyboard.press('Enter')
  await expect(page.getByText('Row saved and verified')).toBeVisible()
  await expect(page.getByText(/^Row 1 of 5/)).toBeVisible()
  await expect(page.getByRole('tab', { name: /^Test 17%$/ })).toBeVisible()

  // Enter accepts the rest; % verified updates after each accept.
  for (let left = 5; left > 0; left--) {
    await expect(page.getByText(new RegExp(`^Row 1 of ${left}`))).toBeVisible()
    await page.keyboard.press('Enter')
  }
  await expect(page.getByRole('heading', { name: 'Nothing left to review in Test' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Test 100%' })).toBeVisible()
  await expect(page.getByTestId('verified-test')).toContainText('100%')
  await expect(page.getByTestId('verified-test')).toContainText('6 of 6')
  await screenshot(page, 'review-done')
})

test('pause and resume the auto-label job', async ({ page, request }) => {
  const datasetId = await uploadImagesOnly(request, `scans-pause-${Date.now()}`, 4)
  const schema = { menu: [{ name: 'text', price: 'number' }], total: 'number' }
  expect((await request.put(`/api/datasets/${datasetId}/schema`, { data: { schema } })).ok()).toBeTruthy()

  // A mock job keeps the run in flight long enough to pause (the real mock job finishes in milliseconds).
  let status = 'running'
  const job = () => ({ id: 'jobpause01', kind: 'autolabel', ref_id: datasetId, status, progress: { done: 3, total: 10, cost_usd: 0.0123, skipped: [] }, error: null, created_at: 'now', last_seq: 4 })
  await page.route(`**/api/datasets/${datasetId}/autolabel`, (route) => route.fulfill({ status: 202, json: { job_id: 'jobpause01', job: job() } }))
  await page.route('**/api/jobs/jobpause01', (route) => route.fulfill({ json: job() }))
  await page.route('**/api/jobs/jobpause01/events', (route) =>
    route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: 'id: 3\ndata: {"seq":3,"type":"progress","done":3,"total":10,"cost_usd":0.0123,"flagged":1,"skipped":[]}\n\n',
    }),
  )
  await page.route('**/api/jobs/jobpause01/pause', (route) => {
    status = 'paused'
    return route.fulfill({ json: job() })
  })
  await page.route('**/api/jobs/jobpause01/resume', (route) => {
    status = 'running'
    return route.fulfill({ json: job() })
  })

  await openReview(page, datasetId)
  await page.getByRole('button', { name: /^Keep the current schema · 3 fields$/ }).click()
  await page.getByRole('button', { name: 'Estimate 4 rows' }).click()
  await page.getByRole('button', { name: /^Start auto-label/ }).click()
  await expect(page.getByText('Labelling 3 of 10')).toBeVisible()
  await expect(page.getByText(/^\$0\.01/)).toBeVisible()

  await page.getByRole('button', { name: 'Pause' }).click()
  await expect(page.getByText('Paused at 3 of 10')).toBeVisible()
  await expect(page.getByText('Auto-label paused')).toBeVisible()
  await expect(page.getByText('Resuming continues from row 4.')).toBeVisible()
  await screenshot(page, 'review-paused')

  await page.getByRole('button', { name: 'Resume' }).click()
  await expect(page.getByText('Labelling 3 of 10')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Pause' })).toBeVisible()
})

for (const theme of ['light', 'dark'] as const) {
  test(`label review fits a 390px phone (${theme})`, async ({ page, request }) => {
    const datasetId = await uploadImagesOnly(request, `scans-mobile-${theme}-${Date.now()}`, 3)
    await page.addInitScript((t) => localStorage.setItem('ocr-studio-theme', t), theme)
    await openReview(page, datasetId, 390)
    await expect(page.getByRole('heading', { name: /has no labels yet$/ })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

    // With labelled rows: the image viewer stacks above the field form, still without sideways scroll.
    const started = await request.post(`/api/datasets/${datasetId}/autolabel`, { data: { scope: 'unlabeled' } })
    expect(started.ok(), await started.text()).toBeTruthy()
    await waitForStatus(request, `/api/jobs/${((await started.json()) as { job_id: string }).job_id}`)
    await page.reload()
    await expect(page.getByText(/^Row 1 of 3/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Next', exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
    await screenshot(page, `review-390-${theme}`)
  })
}
