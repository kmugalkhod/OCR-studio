/**
 * Page discovery: every file in src/pages/*.tsx that exports `route` becomes a route, so adding a page never
 * means editing App.tsx. A page module looks like:
 *
 *   export const route: PageRoute = { path: '/datasets', Component: DatasetsPage }
 *   function DatasetsPage() { ... }
 */
import type { ComponentType } from 'react'

export interface PageRoute {
  /** Router path, e.g. '/datasets' or '/datasets/:id'. */
  path: string
  Component: ComponentType
}

export interface PageModule {
  route?: PageRoute
}

function isRoute(value: unknown): value is PageRoute {
  if (!value || typeof value !== 'object') return false
  const r = value as Partial<PageRoute>
  // A component is a function, or an object for memo()/forwardRef() components.
  const component = typeof r.Component === 'function' || (typeof r.Component === 'object' && r.Component !== null)
  return typeof r.path === 'string' && r.path.startsWith('/') && component
}

/** Routes from `import.meta.glob` modules, sorted by path. Modules without a valid `route` are skipped. */
export function discoverRoutes(modules: Record<string, PageModule>): PageRoute[] {
  const seen = new Map<string, PageRoute>()
  for (const [file, mod] of Object.entries(modules).sort(([a], [b]) => a.localeCompare(b))) {
    if (!isRoute(mod.route)) {
      console.warn(`[pages] ${file} has no valid \`route\` export; skipped`)
      continue
    }
    if (seen.has(mod.route.path)) {
      console.warn(`[pages] ${file} repeats path ${mod.route.path}; skipped`)
      continue
    }
    seen.set(mod.route.path, mod.route)
  }
  return [...seen.values()].sort((a, b) => a.path.localeCompare(b.path))
}

/** Section paths that no discovered page provides yet (they get a placeholder so the sidebar always works). */
export function missingSectionPaths(routes: PageRoute[], sectionPaths: readonly string[]): string[] {
  const provided = new Set(routes.map((r) => r.path))
  return sectionPaths.filter((path) => !provided.has(path))
}
