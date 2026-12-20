import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

const SECTIONS = [
  { label: 'Datasets', path: '/datasets' },
  { label: 'Label Review', path: '/review' },
  { label: 'Playground', path: '/playground' },
  { label: 'Train', path: '/train' },
  { label: 'Evaluate', path: '/evaluate' },
]

test.beforeEach(async ({ page }) => {
  // Reduced motion: screenshots show final states (no 160ms colour transitions), and the path is exercised.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.addInitScript(() => {
    if (!sessionStorage.getItem('e2e-init')) {
      localStorage.removeItem('ocr-studio-theme')
      sessionStorage.setItem('e2e-init', '1')
    }
  })
})

test('the sidebar navigates between the five sections', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/datasets$/)
  const sidebar = page.getByRole('navigation', { name: 'Sections' }).first()
  for (const section of SECTIONS) {
    await sidebar.getByRole('link', { name: section.label }).click()
    await expect(page).toHaveURL(new RegExp(`${section.path}$`))
    await expect(page.getByRole('heading', { level: 2, name: section.label })).toBeVisible()
    await expect(sidebar.getByRole('link', { name: section.label })).toHaveAttribute('aria-current', 'page')
  }
  await screenshot(page, 'shell-evaluate-light')
})

test('the hardware badge shows chip, memory and idle from /api/system', async ({ page, request }) => {
  const system = await (await request.get('/api/system')).json()
  await page.goto('/datasets')
  const badge = page.getByTestId('hardware-badge')
  const memory = `${Number.isInteger(system.memory_gb) ? system.memory_gb : system.memory_gb.toFixed(1)} GB`
  await expect(badge).toContainText(system.chip)
  await expect(badge).toContainText(memory)
  await expect(badge).toContainText(system.busy === 'training' ? 'Training' : 'Idle')
  await expect(badge).toHaveAttribute('role', 'status')
  await expect(page.getByTestId('activity-card')).toContainText(
    system.busy === 'training' ? 'Training' : 'No jobs running',
  )
})

test('the theme toggle persists across a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/datasets')
  const html = page.locator('html')
  await expect(html).not.toHaveClass(/dark/)
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(html).toHaveClass(/dark/)
  await screenshot(page, 'shell-datasets-dark')
  await page.reload()
  await expect(html).toHaveClass(/dark/)
  expect(await page.evaluate(() => localStorage.getItem('ocr-studio-theme'))).toBe('dark')
  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await page.reload()
  await expect(html).not.toHaveClass(/dark/)
})

test('keyboard focus is visible in both themes', async ({ page }) => {
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto('/datasets')
    await expect(page.locator('html')).toHaveClass(scheme === 'dark' ? /dark/ : /^(?!.*dark)/)
    await page.keyboard.press('Tab') // skip link
    await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
    await page.keyboard.press('Tab')
    const focused = page.getByRole('navigation', { name: 'Sections' }).first().getByRole('link', { name: 'Datasets' })
    await expect(focused).toBeFocused()
    const outline = await focused.evaluate((el) => {
      const s = getComputedStyle(el)
      return { style: s.outlineStyle, width: parseFloat(s.outlineWidth) }
    })
    expect(outline.style).not.toBe('none')
    expect(outline.width).toBeGreaterThanOrEqual(2)
  }
})

test('unknown addresses show a not-found page inside the shell', async ({ page }) => {
  await page.goto('/nope')
  await expect(page.getByRole('heading', { level: 2, name: 'Page not found' })).toBeVisible()
  await expect(page.getByTestId('hardware-badge')).toBeVisible()
})

test('phones get the bottom tab bar instead of the sidebar', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/datasets')
  const navs = page.getByRole('navigation', { name: 'Sections' })
  await expect(navs).toHaveCount(1) // the sidebar is display:none, so only the tab bar is exposed
  await navs.getByRole('link', { name: 'Train' }).click()
  await expect(page).toHaveURL(/\/train$/)
  await screenshot(page, 'shell-train-mobile')
})
