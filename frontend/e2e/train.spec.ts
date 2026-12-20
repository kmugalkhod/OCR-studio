import { expect, test, type Page } from '@playwright/test'

import { loadCordSample, screenshot } from './helpers'

// Runs share one server and one training queue, so these tests run in order.
test.describe.configure({ mode: 'serial' })

test.beforeEach(async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await loadCordSample(request, 12) // 10 train / 1 val / 1 test, all verified
})

async function openTrain(page: Page) {
  await page.goto('/train')
  await expect(page.getByRole('heading', { level: 2, name: 'Train' })).toBeVisible()
  await expect(page.getByTestId('tier-card')).toBeVisible()
}

function startButton(page: Page) {
  return page.getByRole('button', { name: 'Start training' })
}

test('the tier card matches /api/system', async ({ page, request }) => {
  const system = await (await request.get('/api/system')).json()
  await openTrain(page)
  const card = page.getByTestId('tier-card')
  const memory = `${Number.isInteger(system.memory_gb) ? system.memory_gb : system.memory_gb.toFixed(1)} GB`
  await expect(card).toContainText(system.chip)
  await expect(card).toContainText(memory)
  const range = system.tier.max_gb === null ? `${system.tier.min_gb} GB+ tier` : `${system.tier.min_gb}–${system.tier.max_gb} GB tier`
  await expect(card).toContainText(range)
  await expect(card).toContainText(system.tier.method === 'qlora' ? 'QLoRA' : 'LoRA')
  // The form starts from the tier's defaults.
  await expect(page.getByLabel('Epochs')).toHaveValue(String(system.tier.epochs))
  await expect(page.getByLabel('LoRA r')).toHaveValue(String(system.tier.lora_r))
})

test('a run streams loss and log lines, then finishes as Done', async ({ page }) => {
  await openTrain(page)
  await page.getByLabel('Epochs').fill('1')
  await startButton(page).click()
  await expect(page.getByText(/^Run \w+ (started|queued)$/)).toBeVisible()
  const live = page.getByTestId('live-run')
  await expect(live.getByTestId('log-console')).toContainText(/step \d+ train_loss/)
  await expect(live.getByRole('img', { name: /train loss \d/ })).toBeVisible()
  await expect(live.getByTestId('run-progress-text')).toContainText(/Epoch 1 of 1 · step \d+ of \d+/)
  await screenshot(page, 'train-live')
  await expect(live.getByText('Done', { exact: true })).toBeVisible({ timeout: 30_000 })
  const runId = (await live.getByRole('heading', { level: 3 }).textContent())?.trim()
  const row = page.getByTestId('runs-table').locator(`tr[data-run-id="${runId}"]`)
  await expect(row.getByText('Done', { exact: true })).toBeVisible()
  await expect(row).toContainText(/\d\.\d{3}/) // best val loss
})

test('a queued run and a running run can both be cancelled', async ({ page }) => {
  await openTrain(page)
  await startButton(page).click()
  await expect(page.getByText(/^Run \w+ started$/)).toBeVisible()
  await startButton(page).click()
  await expect(page.getByText(/^Run \w+ queued$/)).toBeVisible()

  const table = page.getByTestId('runs-table')
  const queuedId = await table
    .locator('tr', { has: page.getByText('Queued', { exact: true }) })
    .first()
    .getAttribute('data-run-id')
  const queuedRow = table.locator(`tr[data-run-id="${queuedId}"]`) // pinned: its status text changes below
  await expect(queuedRow).toContainText(/Waiting for \w+/)
  await queuedRow.getByRole('button', { name: /^Cancel run / }).click()
  await expect(page.getByText(/^Run \w+ cancelled$/).first()).toBeVisible()
  await expect(queuedRow.getByText('Cancelled', { exact: true })).toBeVisible()

  const runningRow = table.locator('tr', { has: page.getByText('Running', { exact: true }) }).first()
  const runningId = await runningRow.getAttribute('data-run-id')
  await runningRow.getByRole('button', { name: `Show run ${runningId}` }).click()
  const live = page.getByTestId('live-run')
  await live.getByRole('button', { name: 'Cancel run' }).click()
  await expect(live.getByText('Cancelled', { exact: true })).toBeVisible({ timeout: 20_000 })
  await expect(table.locator(`tr[data-run-id="${runningId}"]`).getByText('Cancelled', { exact: true })).toBeVisible()
  await screenshot(page, 'train-cancelled')
})

test('Start is disabled with the reason when the test split is not verified', async ({ page }) => {
  await page.route('**/api/datasets', (route) =>
    route.fulfill({
      json: [
        {
          id: 'inv1',
          name: 'invoices-q3',
          source: 'upload',
          total: 400,
          stats: {
            train: { total: 300, labeled: 300, unlabeled: 0, invalid: 0, verified: 0, verified_pct: 0 },
            val: { total: 50, labeled: 50, unlabeled: 0, invalid: 0, verified: 0, verified_pct: 0 },
            test: { total: 50, labeled: 50, unlabeled: 0, invalid: 0, verified: 31, verified_pct: 62 },
          },
        },
      ],
    }),
  )
  await openTrain(page)
  const banner = page.getByTestId('start-blocked')
  await expect(banner).toContainText('Start is disabled: the test split is 62% verified')
  await expect(banner).toContainText('Verify the remaining 19 test rows of invoices-q3')
  await expect(startButton(page)).toBeDisabled()
  const describedBy = await startButton(page).getAttribute('aria-describedby')
  expect(describedBy).toBe(await banner.getAttribute('id'))
  await expect(banner.getByRole('link', { name: 'Open Label Review' })).toHaveAttribute('href', '/review')
  await screenshot(page, 'train-blocked')
})

test('a machine without Apple Silicon explains that training is disabled', async ({ page, request }) => {
  const system = await (await request.get('/api/system')).json()
  await page.route('**/api/system', (route) =>
    route.fulfill({
      json: {
        ...system,
        chip: 'Intel Core i7',
        apple_silicon: false,
        metal: false,
        training: { enabled: false, reason: 'Training needs an Apple Silicon Mac (MLX).' },
      },
    }),
  )
  await openTrain(page)
  await expect(page.getByRole('alert').filter({ hasText: 'Training is disabled on this machine' })).toBeVisible()
  await expect(page.getByTestId('tier-card')).toContainText('Training unavailable')
  await expect(page.getByTestId('tier-card')).toContainText('Intel Core i7')
  await expect(startButton(page)).toBeDisabled()
  await expect(page.getByTestId('start-blocked')).toContainText('Training needs an Apple Silicon Mac (MLX).')
})

test('out-of-range values are flagged and block Start', async ({ page }) => {
  await openTrain(page)
  const epochs = page.getByLabel('Epochs')
  await epochs.fill('0')
  await expect(epochs).toHaveAttribute('aria-invalid', 'true')
  await expect(page.getByText('From 1 to 50')).toBeVisible()
  await expect(startButton(page)).toBeDisabled()
  await epochs.fill('2')
  await expect(startButton(page)).toBeEnabled()
})
