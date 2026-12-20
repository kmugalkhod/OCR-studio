import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

type EmptyStateProps = {
  /** Short title, e.g. "No datasets yet". */
  title: string
  /** One sentence that names what to do next. */
  description?: ReactNode
  /** Buttons for the next action (at most one primary). */
  actions?: ReactNode
  /** Small print under the actions, e.g. where data comes from. */
  hint?: ReactNode
  /** Replace the default line illustration, or pass `null` to hide it. */
  illustration?: ReactNode | null
  className?: string
}

/** Two stacked documents, from the approved mockup (emptyArt). */
function DocumentsArt() {
  return (
    <svg className="mb-1.5 h-[92px] w-[132px]" viewBox="0 0 132 92" aria-hidden="true">
      <rect x="22" y="10" width="52" height="72" rx="4" fill="hsl(var(--card))" stroke="hsl(var(--border))" />
      <rect x="58" y="16" width="52" height="70" rx="4" fill="hsl(var(--card))" stroke="hsl(var(--input))" />
      <rect x="66" y="28" width="30" height="4" rx="2" fill="hsl(var(--muted))" />
      <rect x="66" y="38" width="36" height="3" rx="1.5" fill="hsl(var(--muted))" />
      <rect x="66" y="46" width="24" height="3" rx="1.5" fill="hsl(var(--muted))" />
      <rect x="66" y="62" width="36" height="5" rx="2" fill="hsl(var(--primary) / .25)" />
    </svg>
  )
}

/** Empty state: line illustration, display-type title, one sentence of guidance and the next actions. */
export function EmptyState({ title, description, actions, hint, illustration, className }: EmptyStateProps) {
  return (
    <div className={cn('grid justify-items-center gap-2.5 px-6 py-14 text-center', className)}>
      {illustration === undefined ? <DocumentsArt /> : illustration}
      <h3 className="text-[1.375rem] font-bold tracking-[-0.02em] [font-family:var(--font-display)] [font-stretch:110%]">
        {title}
      </h3>
      {description ? (
        <p className="m-0 max-w-[52ch] text-sm text-[hsl(var(--muted-foreground))]">{description}</p>
      ) : null}
      {actions ? <div className="mt-1.5 flex flex-wrap items-center justify-center gap-2">{actions}</div> : null}
      {hint ? <p className="mt-2 text-xs text-[hsl(var(--muted-foreground))]">{hint}</p> : null}
    </div>
  )
}
