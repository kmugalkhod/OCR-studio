// Run with: npm test (node --test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { discoverRoutes, missingSectionPaths, type PageModule } from './pages.ts'

const Page = () => null

test('every module exporting a route becomes a route, sorted by path', () => {
  const modules: Record<string, PageModule> = {
    './pages/Train.tsx': { route: { path: '/train', Component: Page } },
    './pages/Datasets.tsx': { route: { path: '/datasets', Component: Page } },
    './pages/DatasetDetail.tsx': { route: { path: '/datasets/:id', Component: Page } },
  }
  assert.deepEqual(
    discoverRoutes(modules).map((r) => r.path),
    ['/datasets', '/datasets/:id', '/train'],
  )
})

test('modules without a valid route, or repeating a path, are skipped', () => {
  const warn = console.warn
  console.warn = () => {}
  try {
    const modules = {
      './pages/a.tsx': {},
      './pages/b.tsx': { route: { path: 'no-slash', Component: Page } },
      './pages/c.tsx': { route: { path: '/c', Component: Page } },
      './pages/d.tsx': { route: { path: '/c', Component: Page } },
    } as unknown as Record<string, PageModule>
    assert.deepEqual(
      discoverRoutes(modules).map((r) => r.path),
      ['/c'],
    )
  } finally {
    console.warn = warn
  }
})

test('sections without a page are reported so the shell can show a placeholder', () => {
  const routes = discoverRoutes({ './pages/Datasets.tsx': { route: { path: '/datasets', Component: Page } } })
  assert.deepEqual(missingSectionPaths(routes, ['/datasets', '/review', '/train']), ['/review', '/train'])
})
