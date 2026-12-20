import { expect, test } from '@playwright/test'

import { loadCordSample } from './helpers'

// QA (T-14): at 390px the D-1 mockup stacks the compare results in one column.
test.use({ viewport: { width: 390, height: 844 } })

test('compare at 390px stacks the 3 results without horizontal scroll', async ({ page, request }) => {
  test.fail(true, 'T-14 QA bug: compare grid keeps 3 columns at 390px; remove with the fix')
  await loadCordSample(request, 6)
  await page.goto('/playground')
  await page.getByRole('switch', { name: 'Compare' }).click()
  await page.getByRole('button', { name: 'Use a CORD test image' }).click()
  const cards = page.getByTestId('compare-grid').getByTestId('ocr-result')
  await expect(cards).toHaveCount(3)
  const xs = new Set<number>()
  for (const card of await cards.all()) {
    const box = await card.boundingBox()
    expect(box?.width ?? 0).toBeGreaterThan(300)
    xs.add(Math.round(box?.x ?? 0))
  }
  expect(xs.size).toBe(1)
  const [scrollWidth, innerWidth] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth)
})
