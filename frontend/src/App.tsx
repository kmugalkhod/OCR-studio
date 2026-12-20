import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useMemo } from 'react'
import { createBrowserRouter, Navigate, RouterProvider, type RouteObject } from 'react-router-dom'

import { AppShell, PageHead } from '@/components/AppShell'
import { Toaster } from '@/components/ui/sonner'
import { discoverRoutes, missingSectionPaths, type PageModule } from '@/lib/pages'
import { SECTIONS } from '@/lib/sections'

/* Every src/pages/*.tsx that exports `route` is routed; nothing here changes when a page is added. */
const pageModules = import.meta.glob<PageModule>('./pages/*.tsx', { eager: true })

/** Shown for a section whose page has not been built yet, so the sidebar always navigates. */
function SectionPlaceholder({ path }: { path: string }) {
  const section = SECTIONS.find((s) => s.path === path)
  return <PageHead title={section?.label ?? 'OCR Studio'} description={section?.description} />
}

function NotFound() {
  return <PageHead title="Page not found" description="This address does not match any section. Pick one from the sidebar." />
}

function buildRoutes(modules: Record<string, PageModule>): RouteObject[] {
  const pages = discoverRoutes(modules)
  const children: RouteObject[] = [
    { index: true, element: <Navigate to={SECTIONS[0].path} replace /> },
    ...pages.map(({ path, Component }) => ({ path, Component })),
    ...missingSectionPaths(
      pages,
      SECTIONS.map((s) => s.path),
    ).map((path) => ({ path, element: <SectionPlaceholder path={path} /> })),
    { path: '*', element: <NotFound /> },
  ]
  return [{ path: '/', element: <AppShell />, children }]
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 2000 } },
})

export function App() {
  const router = useMemo(() => createBrowserRouter(buildRoutes(pageModules)), [])
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <Toaster />
    </QueryClientProvider>
  )
}
