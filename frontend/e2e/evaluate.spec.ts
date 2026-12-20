import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

import { screenshot, waitForStatus } from './helpers'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const venvPython = path.join(repoRoot, '.venv', 'bin', 'python')
const python = existsSync(venvPython) ? venvPython : 'python3'

/** A small labelled receipts zip: 6 train and 6 test rows with distinct images and CORD-shaped labels. */
function receiptsZip(): Buffer {
  const file = path.join(mkdtempSync(path.join(tmpdir(), 'ocr-e2e-eval-')), 'receipts.zip')
  const script = [
    'from pathlib import Path',
    'from fixtures.zipfactory import cord_fields, labels_jsonl, make_zip, png_bytes',
    'files, lines = {}, []',
    'for i in range(12):',
    '    name = f"r{i:02d}.png"',
    '    files[f"images/{name}"] = png_bytes((i * 20 % 256, i * 7 % 256, 90), (6, 8))',
    '    lines.append({"image": name, "fields": cord_fields(f"{i + 1},000"), "split": "test" if i % 2 else "train"})',
    'files["labels.jsonl"] = labels_jsonl(lines)',
    `make_zip(files, Path(${JSON.stringify(file)}))`,
  ].join('\n')
  execFileSync(python, ['-c', script], {
    cwd: path.join(repoRoot, 'backend', 'tests'),
    env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'backend') },
  })
  return readFileSync(file)
}

interface EvalOut {
  id: string
  status: string
  metrics: {
    base_model: string | null
    models: Record<string, { micro_f1: number; valid_json: number }>
    leaderboard: { model: string; micro_f1: number }[]
    gates: { gates_passed: boolean; reasons: string[]; runs: Record<string, { gates_passed: boolean; reasons: string[]; checks: { name: string; passed: boolean; detail: string }[] }> } | null
  }
}

let runModel = ''
let datasetName = ''

test.beforeAll(async ({ request }) => {
  datasetName = `eval-receipts-${Date.now()}`
  const upload = await request.post('/api/datasets', {
    multipart: { name: datasetName, zip: { name: 'receipts.zip', mimeType: 'application/zip', buffer: receiptsZip() } },
  })
  expect(upload.ok(), await upload.text()).toBeTruthy()
  const { dataset } = (await upload.json()) as { dataset: { id: string } }
  const res = await request.post('/api/runs', { data: { dataset_id: dataset.id, hyperparams: { epochs: 1 } } })
  expect(res.ok(), await res.text()).toBeTruthy()
  const run = (await res.json()) as { id: string }
  await waitForStatus(request, `/api/runs/${run.id}`)
  runModel = `run:${run.id}`
})

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
})

async function startEval(page: Page): Promise<string> {
  await page.goto('/evaluate')
  await page.getByLabel('Dataset · test split').click()
  await page.getByRole('option', { name: new RegExp(`^${datasetName}`) }).click()
  const picker = page.getByTestId('model-picker')
  // Defaults: the tier's base model and Claude; add the trained run.
  await expect(picker.getByRole('checkbox', { checked: true })).toHaveCount(2)
  await expect(picker.getByRole('checkbox', { name: /Claude/ })).toHaveAttribute('aria-checked', 'true')
  await picker.getByRole('checkbox', { name: new RegExp(`^Run ${runModel.slice(4)}`) }).click()
  const created = page.waitForResponse((r) => r.url().endsWith('/api/evals') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Run evaluation' }).click()
  const body = (await (await created).json()) as { eval_id: string }
  return body.eval_id
}

test('run an eval: live progress, leaderboard, chart tabs, worst samples and export', async ({ page, request }) => {
  // Hold the event stream briefly so the progress card is seen at 0% before it advances.
  await page.route('**/api/evals/*/events', async (route) => {
    await new Promise((r) => setTimeout(r, 1200))
    await route.continue()
  })
  const evalId = await startEval(page)

  const progress = page.getByRole('progressbar', { name: `${runModel} progress` })
  await expect(page.getByText(/Evaluating on /)).toBeVisible()
  await expect(progress).toHaveAttribute('aria-valuenow', '0')
  await screenshot(page, 'evaluate-running')
  await expect(page.getByRole('heading', { name: 'Leaderboard' })).toBeVisible({ timeout: 60_000 })

  const ev = (await (await request.get(`/api/evals/${evalId}`)).json()) as EvalOut
  expect(ev.status).toBe('done')
  const table = page.getByRole('table').filter({ hasText: 'Micro-F1' })
  for (const row of ev.metrics.leaderboard) {
    await expect(table.getByRole('row', { name: new RegExp(`^${row.model.replace(':', '.')}`) })).toContainText(row.micro_f1.toFixed(3))
  }
  const top = ev.metrics.leaderboard[0]
  const topRow = table.getByRole('row', { name: new RegExp(`^${top.model.replace(':', '.')}`) })
  await expect(topRow.locator('td').first()).toContainText('best')
  expect(await table.locator('td[data-best]').count()).toBeGreaterThanOrEqual(6)

  // Gates are evaluated because a trained run is in the eval.
  await expect(page.getByText(new RegExp(`Quality gates (passed|failed) for ${runModel}`))).toBeVisible()

  // Chart + tabs.
  await expect(page.getByRole('img', { name: /^F1 per field\./ })).toBeVisible()
  await expect(page.locator('.recharts-bar-rectangle').first()).toBeVisible()
  await screenshot(page, 'evaluate-results')
  await page.getByRole('tab', { name: 'By field type' }).click()
  await expect(page.getByRole('img', { name: /^F1 per field type\./ })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Type' })).toBeVisible()
  await expect(page.getByRole('rowheader', { name: 'list item' })).toBeVisible()
  await screenshot(page, 'evaluate-by-type')

  // Worst samples: 5 cards with a gold vs prediction diff each.
  await page.getByRole('tab', { name: ev.metrics.base_model!, exact: true }).click()
  const samples = page.getByTestId('worst-sample')
  await expect(samples).toHaveCount(5)
  for (let i = 0; i < 5; i++) await expect(samples.nth(i).getByRole('region', { name: 'Gold versus prediction' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Gold versus prediction' }).filter({ hasText: /^gold|\ngold/ }).first()).toBeVisible()
  await samples.first().scrollIntoViewIfNeeded()
  await screenshot(page, 'evaluate-worst-samples')

  // Export downloads report.md.
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', { name: 'Export report.md' }).click()])
  expect(download.suggestedFilename()).toMatch(/report\.md$/)
  const stream = await download.createReadStream()
  const text = await new Promise<string>((resolve) => {
    let out = ''
    stream.on('data', (c) => (out += c))
    stream.on('end', () => resolve(out))
  })
  expect(text).toContain(`# Evaluation ${evalId}`)
  await expect(page.getByText('report.md downloaded')).toBeVisible()
  await expect(page.getByRole('link', { name: 'chart.png' })).toHaveAttribute('href', `/api/evals/${evalId}/chart.png`)
})

test('the gates banner lists every reason when gates fail', async ({ page }) => {
  await page.route(/\/api\/evals\/[^/]+$/, async (route) => {
    const res = await route.fetch()
    const body = (await res.json()) as EvalOut
    if (body.metrics?.gates) {
      const run = Object.keys(body.metrics.gates.runs)[0]
      body.metrics.gates = {
        gates_passed: false,
        reasons: [`${run}: valid_json: valid JSON 93.0% (minimum 95%)`, `${run}: beats_base: micro-F1 0.598 vs base 0.612`],
        runs: {
          [run]: {
            gates_passed: false,
            reasons: ['valid_json: valid JSON 93.0% (minimum 95%)', 'beats_base: micro-F1 0.598 vs base 0.612'],
            checks: [
              { name: 'valid_json', passed: false, detail: 'valid JSON 93.0% (minimum 95%)' },
              { name: 'beats_base', passed: false, detail: 'micro-F1 0.598 vs base 0.612' },
              { name: 'all_fields_present', passed: true, detail: 'all schema fields present' },
            ],
          },
        },
      }
    }
    await route.fulfill({ response: res, json: body })
  })
  await page.goto('/evaluate')
  const banner = page.getByRole('alert').filter({ hasText: 'Quality gates failed' })
  await expect(banner).toBeVisible({ timeout: 30_000 })
  await expect(banner).toContainText('(2 of 3)')
  await expect(banner).toContainText('Valid JSON: valid JSON 93.0% (minimum 95%)')
  await expect(banner).toContainText('Beats base: micro-F1 0.598 vs base 0.612')
  await expect(banner).toContainText('Passed: Every schema field reported')
  await screenshot(page, 'evaluate-gates-failed')
})

test('a 409 for unverified test rows blocks the run with the count', async ({ page }) => {
  await page.route('**/api/evals', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 409, json: { detail: '19 test row(s) are not verified yet. Review them before evaluating.', count: 19 } })
      : route.continue(),
  )
  await page.goto('/evaluate')
  await page.getByRole('button', { name: 'Run evaluation' }).click()
  const banner = page.getByRole('alert').filter({ hasText: 'Evaluation is blocked' })
  await expect(banner).toContainText('19 test rows are not verified')
  await expect(banner.getByRole('link', { name: 'Review 19 rows' })).toHaveAttribute('href', '/review')
  await expect(page.getByRole('button', { name: 'Run evaluation' })).toBeDisabled()
  await screenshot(page, 'evaluate-blocked')
})
