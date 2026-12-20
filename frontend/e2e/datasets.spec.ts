import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const venvPython = path.join(repoRoot, '.venv', 'bin', 'python')
const python = existsSync(venvPython) ? venvPython : 'python3'

/** The AC-1 zip (PNG, JPG, 2-page PDF, one label for a missing image) from the backend test fixtures. */
function ac1Zip(): string {
  const file = path.join(mkdtempSync(path.join(tmpdir(), 'ocr-e2e-zip-')), 'clinic-forms.zip')
  execFileSync(python, ['-c', `from fixtures.zipfactory import ac1_zip; from pathlib import Path; ac1_zip(Path(${JSON.stringify(file)}))`], {
    cwd: path.join(repoRoot, 'backend', 'tests'),
    env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'backend') },
  })
  return file
}

/** Ask for a small CORD import whenever the page posts the sample request. */
async function smallCord(page: Page, limit = 20): Promise<void> {
  await page.route('**/api/datasets/sample/cord*', (route) => {
    const url = new URL(route.request().url())
    url.searchParams.set('limit', String(limit))
    return route.continue({ url: url.toString() })
  })
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
})

test('empty, loading and error states render', async ({ page }) => {
  let release: () => void = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/api/datasets', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    await gate
    return route.fulfill({ json: [] })
  })
  await page.goto('/datasets')
  await expect(page.getByLabel('Loading datasets')).toHaveAttribute('aria-busy', 'true')
  release()
  await expect(page.getByRole('heading', { name: 'No datasets yet' })).toBeVisible()
  await expect(page.getByText('Reads dataset/cord-v2/data/*.parquet')).toBeVisible()
  await screenshot(page, 'datasets-empty')

  await page.unroute('**/api/datasets')
  await page.route('**/api/datasets', (route) =>
    route.request().method() === 'GET' ? route.fulfill({ status: 500, json: { detail: 'registry.db is locked' } }) : route.continue(),
  )
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: 'Could not load datasets' })
  await expect(alert).toBeVisible({ timeout: 20_000 })
  await expect(alert).toContainText('registry.db is locked')
  await expect(alert.getByRole('button', { name: 'Retry' })).toBeVisible()
  await screenshot(page, 'datasets-error')
})

test('Load CORD creates a card with the right counts and toasts', async ({ page, request }) => {
  await smallCord(page)
  await page.goto('/datasets')
  await page.getByRole('button', { name: 'Load CORD sample' }).first().click()
  await expect(page.getByText(/CORD sample (loaded|is already loaded)/)).toBeVisible()

  const list = (await (await request.get('/api/datasets')).json()) as {
    id: string
    name: string
    total: number
    splits: Record<string, number>
    source: string
  }[]
  const cord = list.find((d) => d.source === 'cord')
  expect(cord).toBeTruthy()
  const card = page.getByRole('link', { name: new RegExp(`^Dataset ${cord!.name}`) })
  await expect(card).toBeVisible()
  await expect(card).toContainText(`Train ${cord!.splits.train}`)
  await expect(card).toContainText(`Val ${cord!.splits.val}`)
  await expect(card).toContainText(`Test ${cord!.splits.test}`)
  await expect(card.locator('dd').first()).toHaveText(cord!.total.toLocaleString('en-US'))
  await expect(card).toContainText('Labelled')
  await screenshot(page, 'datasets-cord')
})

test('uploading the AC-1 zip shows the report with the invalid row', async ({ page }) => {
  await page.goto('/datasets')
  await page.getByRole('button', { name: 'Upload zip' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Upload a dataset' })
  await expect(dialog).toBeVisible()

  // Keyboard: the dropzone is a button that opens the file picker with Enter.
  const zone = dialog.getByRole('button', { name: 'Choose a zip file or drag one here' })
  await zone.focus()
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.keyboard.press('Enter')])
  await chooser.setFiles(ac1Zip())
  await expect(dialog.getByLabel('Name')).toHaveValue('clinic-forms')
  await dialog.getByLabel('Name').fill(`clinic-forms-${Date.now()}`)

  // The schema editor flags an invalid template live and blocks the import.
  const editor = dialog.locator('.cm-content')
  await editor.click()
  await page.keyboard.insertText('{\n  "total": "money"\n}')
  await expect(dialog.getByRole('alert')).toContainText('Line 2: unknown type "money" for total. Use text, number or date.')
  await expect(dialog.getByRole('button', { name: 'Import dataset' })).toBeDisabled()
  await screenshot(page, 'datasets-upload-schema-invalid')
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.press('Backspace')
  await expect(dialog.getByText('Leave empty to infer the schema from labels.jsonl.')).toBeVisible()

  await dialog.getByRole('button', { name: 'Import dataset' }).click()
  await expect(page.getByText('Dataset imported')).toBeVisible({ timeout: 30_000 })
  const report = page.getByRole('region', { name: 'Import report' })
  await expect(report).toContainText('imported with 1 invalid row')
  await expect(report).toContainText('5 rows saved')
  await expect(report.getByRole('cell', { name: 'images/missing.png' })).toBeVisible()
  await screenshot(page, 'datasets-upload-report')
})

test('detail shows thumbnails, the report table and live schema validation', async ({ page, request }) => {
  const list = (await (await request.get('/api/datasets')).json()) as { id: string; name: string; source: string; splits: Record<string, number> }[]
  const target = list.find((d) => d.name.startsWith('clinic-forms')) ?? list[0]
  expect(target, 'a dataset from the previous tests').toBeTruthy()
  await page.goto(`/datasets/${target.id}`)
  await expect(page.getByRole('heading', { level: 2, name: target.name })).toBeVisible()

  const thumbs = page.locator('figure img')
  await expect(thumbs.first()).toBeVisible()
  expect(await thumbs.count()).toBeGreaterThan(0)
  await expect.poll(() => thumbs.first().evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
  await expect(page.getByText(/^Showing 1–\d+ of \d+$/)).toBeVisible()

  await expect(page.getByRole('cell', { name: 'Validation' })).toBeVisible()
  await expect(page.getByText('Test · locked').first()).toBeVisible()
  if (target.name.startsWith('clinic-forms')) {
    await expect(page.getByRole('cell', { name: 'images/missing.png' })).toBeVisible()
  }

  await page.getByRole('tab', { name: /^Test/ }).click()
  await expect(page.getByText(/^Showing 1–\d+ of \d+$/)).toContainText(`of ${target.splits.test}`)
  await screenshot(page, 'dataset-detail')

  await page.getByRole('button', { name: 'Edit schema' }).click()
  const editor = page.locator('.cm-content')
  await editor.click()
  await page.keyboard.press('ControlOrMeta+End')
  await page.keyboard.insertText(',')
  await expect(page.getByRole('alert').filter({ hasText: /^Line \d+: / })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Save and re-validate/ })).toBeDisabled()
  await expect(page.getByText('1 error')).toBeVisible()
  await screenshot(page, 'dataset-detail-schema-invalid')
  await page.getByRole('button', { name: 'Discard' }).click()
  await expect(page.getByText('1 error')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Edit schema' })).toBeEnabled()
  await expect(page.getByRole('region', { name: 'Schema template' })).toContainText('"total"')
})
