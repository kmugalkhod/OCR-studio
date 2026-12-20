import { expect, test } from '@playwright/test'

/* QA (T-10): no horizontal scroll on the datasets pages at phone width (390px), in both themes. */
for (const theme of ['light', 'dark'] as const) {
  test(`datasets list has no horizontal scroll at 390px (${theme})`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.addInitScript((t) => localStorage.setItem('ocr-studio-theme', t), theme)
    await page.goto('/datasets')
    await expect(page.getByRole('heading', { level: 2, name: 'Datasets' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  })

  test(`dataset detail has no horizontal scroll at 390px (${theme})`, async ({ page, request }) => {
    // Known bug (QA T-10): the rows card (thumbnail grid + split tabs + filter) is ~500px wide at 390px.
    test.fail(true, 'QA bug T-10: dataset detail overflows horizontally at 390px')
    const list = (await (await request.get('/api/datasets')).json()) as { id: string; total: number }[]
    const target = list.find((d) => d.total > 0)
    test.skip(!target, 'needs a dataset with rows')
    await page.setViewportSize({ width: 390, height: 844 })
    await page.addInitScript((t) => localStorage.setItem('ocr-studio-theme', t), theme)
    await page.goto(`/datasets/${target!.id}`)
    await expect(page.getByText(/^Showing 1–/)).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  })
}
