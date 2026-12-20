import type { ReactNode } from 'react'
import { NavLink, Outlet } from 'react-router-dom'

import { Sidebar } from '@/components/Sidebar'
import { TopBar } from '@/components/TopBar'
import { cn } from '@/lib/utils'
import { SECTION_ICONS, SECTIONS } from '@/lib/sections'

/** Mobile (≤ 700px) bottom tab bar that replaces the sidebar. */
function TabBar() {
  return (
    <nav
      aria-label="Sections"
      className="sticky bottom-0 z-[5] hidden grid-cols-5 border-t border-border bg-card px-1 pb-2.5 pt-1.5 [grid-area:tab] max-[700px]:grid"
    >
      {SECTIONS.map((section) => {
        const Icon = SECTION_ICONS[section.key]
        return (
          <NavLink
            key={section.key}
            to={section.path}
            className={({ isActive }) =>
              cn(
                'grid justify-items-center gap-0.5 rounded-md py-1 text-[10.5px] font-medium text-muted-foreground',
                isActive && 'text-primary',
              )
            }
          >
            <Icon className="size-5" aria-hidden="true" />
            <span>{section.short}</span>
          </NavLink>
        )
      })}
    </nav>
  )
}

/** Shell: graphite sidebar, translucent top bar, and the main area with the page-head wash (DESIGN.md → Layout). */
export function AppShell() {
  return (
    <div className="grid min-h-dvh grid-cols-[240px_minmax(0,1fr)] grid-rows-[52px_1fr] [grid-template-areas:'side_top'_'side_main'] max-[700px]:grid-cols-[minmax(0,1fr)] max-[700px]:grid-rows-[52px_1fr_auto] max-[700px]:[grid-template-areas:'top'_'main'_'tab']">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-card px-3 py-2 text-sm font-medium text-foreground shadow-overlay focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        Skip to content
      </a>
      <Sidebar />
      <TopBar />
      <main
        id="main"
        tabIndex={-1}
        className="page-wash min-w-0 px-8 pb-12 pt-7 [grid-area:main] focus:outline-none max-[700px]:px-4 max-[700px]:pb-7 max-[700px]:pt-[22px]"
      >
        <Outlet />
      </main>
      <TabBar />
    </div>
  )
}

/** Page head: title, one-sentence description, and actions on the right (at most one primary action). */
export function PageHead({
  title,
  description,
  actions,
  crumb,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
  crumb?: ReactNode
}) {
  return (
    <div className="mb-[26px] flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 flex-[1_1_360px]">
        {crumb && (
          <div className="mb-1.5 flex items-center gap-1.5 text-sm font-medium text-muted-foreground">{crumb}</div>
        )}
        <h2 className="m-0 mb-2 font-display text-3xl font-[750] leading-[1.05] tracking-[-0.025em] stretch-112 max-[700px]:text-2xl">
          {title}
        </h2>
        {description && (
          <p className="m-0 max-w-[58ch] text-[0.9375rem] leading-[1.55] text-muted-foreground">{description}</p>
        )}
      </div>
      {actions && (
        <div className="flex flex-wrap items-center gap-2 max-[700px]:w-full max-[700px]:[&>*]:flex-1">{actions}</div>
      )}
    </div>
  )
}
