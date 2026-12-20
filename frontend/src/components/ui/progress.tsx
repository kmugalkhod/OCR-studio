import * as ProgressPrimitive from '@radix-ui/react-progress'
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef } from 'react'

import { cn } from '@/lib/utils'

type ProgressProps = ComponentPropsWithoutRef<typeof ProgressPrimitive.Root> & {
  /** 0–100. */
  value?: number | null
  /** 8px track instead of 6px. */
  size?: 'default' | 'lg'
  /** Paused jobs show a muted bar; done can show success. */
  tone?: 'primary' | 'paused' | 'success'
}

const TONE = {
  primary: 'bg-[hsl(var(--primary))]',
  paused: 'bg-[hsl(var(--muted-foreground))]',
  success: 'bg-[hsl(var(--success))]',
} as const

/** Progress bar (role=progressbar). Always give it an `aria-label` or `aria-labelledby`. */
export const Progress = forwardRef<ElementRef<typeof ProgressPrimitive.Root>, ProgressProps>(
  ({ className, value, size = 'default', tone = 'primary', ...props }, ref) => {
    const pct = Math.max(0, Math.min(100, value ?? 0))
    return (
      <ProgressPrimitive.Root
        ref={ref}
        value={value ?? null}
        className={cn(
          'relative w-full overflow-hidden rounded-full bg-[hsl(var(--muted))]',
          size === 'lg' ? 'h-2' : 'h-1.5',
          className,
        )}
        {...props}
      >
        <ProgressPrimitive.Indicator
          className={cn(
            'h-full rounded-full transition-[width] duration-[160ms] ease-[cubic-bezier(.16,1,.3,1)] motion-reduce:transition-none',
            TONE[tone],
          )}
          style={{ width: `${pct}%` }}
        />
      </ProgressPrimitive.Root>
    )
  },
)
Progress.displayName = 'Progress'
