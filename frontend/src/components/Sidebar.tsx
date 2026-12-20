import { ScanLine } from 'lucide-react'
import { NavLink } from 'react-router-dom'

import { cn } from '@/lib/utils'
import { SECTION_ICONS, SECTIONS, type Section } from '@/lib/sections'
import { progressFraction, unverifiedCount, useActiveRun, useDatasets, useSystem } from '@/lib/system'

function useCounts(): Partial<Record<Section['key'], number>> {
  const { data } = useDatasets()
  if (!data) return {}
  return { datasets: data.length, review: unverifiedCount(data) }
}

/** Activity card pinned at the foot of the sidebar: the running training job, or "No jobs running". */
function ActivityCard() {
  const { data: system } = useSystem()
  const busy = system?.busy === 'training'
  const { run, job } = useActiveRun(busy)
  const fraction = progressFraction(job?.progress)
  const pct = fraction === null ? null : Math.round(fraction * 100)
  return (
    <div
      className="mt-auto grid gap-1.5 rounded-md border border-sidebar-border bg-sidebar-hover p-2.5 text-xs text-sidebar-muted"
      aria-label="Background jobs"
      role="group"
      data-testid="activity-card"
    >
      {busy ? (
        <>
          <div className="flex justify-between gap-1.5">
            <b className="font-medium text-sidebar-foreground">{run ? `Training ${run.id}` : 'Training'}</b>
            {pct !== null && <span className="tabular">{pct}%</span>}
          </div>
          {pct !== null && (
            <div
              className="h-1.5 overflow-hidden rounded-full bg-sidebar-border"
              role="progressbar"
              aria-label="Training progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct}
            >
              <div className="h-full origin-left rounded-full bg-sidebar-accent" style={{ transform: `scaleX(${fraction})` }} />
            </div>
          )}
          <div className="flex justify-between gap-1.5">
            <span>Running</span>
            <NavLink to="/train" className="underline-offset-2 hover:text-sidebar-foreground hover:underline">
              Open Train
            </NavLink>
          </div>
        </>
      ) : (
        <>
          <div className="flex justify-between gap-1.5">
            <span>No jobs running</span>
          </div>
          <div>Training, evals and auto-label jobs show here.</div>
        </>
      )}
    </div>
  )
}

/** Full-height graphite sidebar (dark in both themes): brand, the five sections with counts, activity card. */
export function Sidebar() {
  const counts = useCounts()
  return (
    <nav
      aria-label="Sections"
      className="sidebar-scope flex flex-col gap-0.5 border-r border-sidebar-border bg-sidebar px-3 py-3.5 text-sidebar-foreground [grid-area:side] max-[700px]:hidden"
    >
      <div className="flex items-center gap-2.5 px-2 pb-[18px] pt-1">
        <span className="grid size-7 place-items-center rounded-lg bg-sidebar-accent text-sidebar">
          <ScanLine className="size-4" aria-hidden="true" />
        </span>
        <div>
          <b className="block font-display text-base font-[750] leading-tight tracking-[-0.01em] text-sidebar-foreground stretch-115">
            OCR Studio
          </b>
          <span className="block text-[10.5px] font-medium text-sidebar-muted">Local VLM workbench</span>
        </div>
      </div>
      {SECTIONS.map((section) => {
        const Icon = SECTION_ICONS[section.key]
        const count = counts[section.key]
        return (
          <NavLink
            key={section.key}
            to={section.path}
            className={({ isActive }) =>
              cn(
                'group flex h-9 items-center gap-2.5 rounded-md px-2.5 text-base font-medium transition-colors ease-out',
                // The active item keeps its look on hover (the mockup's aria-current rule outranks :hover).
                isActive
                  ? 'bg-sidebar-active text-sidebar-foreground shadow-[inset_0_0_0_1px_hsl(var(--sidebar-accent)/0.22)]'
                  : 'text-sidebar-muted hover:bg-sidebar-hover hover:text-sidebar-foreground',
              )
            }
          >
            <Icon className="size-[17px] group-aria-[current=page]:text-sidebar-accent" aria-hidden="true" />
            {section.label}
            {count !== undefined && count > 0 && (
              <span
                className="ml-auto rounded-full bg-sidebar-hover px-[7px] py-px text-xs tabular text-sidebar-muted"
                aria-label={`${count} ${section.key === 'review' ? 'rows to review' : 'items'}`}
              >
                {count}
              </span>
            )}
          </NavLink>
        )
      })}
      <ActivityCard />
    </nav>
  )
}
