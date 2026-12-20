import {
  Check,
  CircleX,
  Loader2,
  Lock,
  Pause,
  Square,
  TriangleAlert,
  X,
  type LucideIcon,
} from 'lucide-react'
import type { HTMLAttributes } from 'react'

import { cn } from '@/lib/utils'

export type ChipTone = 'neutral' | 'success' | 'warning' | 'danger' | 'info' | 'outline' | 'lock'

/** Statuses from DESIGN.md "StatusChip". API spellings (completed, succeeded, error) map onto them. */
export type ChipStatus =
  | 'running'
  | 'queued'
  | 'done'
  | 'failed'
  | 'cancelled'
  | 'paused'
  | 'valid'
  | 'invalid'
  | 'verified'
  | 'unverified'
  | 'locked'
  | 'low_confidence'

const TONES: Record<ChipTone, string> = {
  neutral:
    'bg-[hsl(var(--muted))] text-[hsl(var(--muted-foreground))] border-[hsl(var(--border))]',
  success: 'bg-[hsl(var(--success-soft))] text-[hsl(var(--success))]',
  warning: 'bg-[hsl(var(--warning-soft))] text-[hsl(var(--warning))]',
  danger: 'bg-[hsl(var(--danger-soft))] text-[hsl(var(--danger))]',
  info: 'bg-[hsl(var(--info-soft))] text-[hsl(var(--info))]',
  outline: 'bg-transparent text-[hsl(var(--foreground))] border-[hsl(var(--input))]',
  lock: 'bg-[hsl(var(--foreground))] text-[hsl(var(--background))]',
}

const STATUSES: Record<ChipStatus, { tone: ChipTone; label: string; icon: LucideIcon; spin?: boolean }> = {
  running: { tone: 'info', label: 'Running', icon: Loader2, spin: true },
  queued: { tone: 'neutral', label: 'Queued', icon: Square },
  done: { tone: 'success', label: 'Done', icon: Check },
  failed: { tone: 'danger', label: 'Failed', icon: X },
  cancelled: { tone: 'neutral', label: 'Cancelled', icon: CircleX },
  paused: { tone: 'warning', label: 'Paused', icon: Pause },
  valid: { tone: 'success', label: 'Valid JSON', icon: Check },
  invalid: { tone: 'danger', label: 'Invalid JSON', icon: X },
  verified: { tone: 'success', label: 'Verified', icon: Check },
  unverified: { tone: 'warning', label: 'Unverified', icon: TriangleAlert },
  locked: { tone: 'lock', label: 'Test · locked', icon: Lock },
  low_confidence: { tone: 'warning', label: 'Low confidence', icon: TriangleAlert },
}

const ALIASES: Record<string, ChipStatus> = {
  completed: 'done',
  succeeded: 'done',
  success: 'done',
  error: 'failed',
  canceled: 'cancelled',
  pending: 'queued',
  low: 'low_confidence',
  'low-confidence': 'low_confidence',
}

function resolve(status: string): ChipStatus | undefined {
  const key = status.trim().toLowerCase()
  if (key in STATUSES) return key as ChipStatus
  return ALIASES[key]
}

type StatusChipProps = Omit<HTMLAttributes<HTMLSpanElement>, 'children'> & {
  /** A known status (or an API spelling of one). Unknown values render as a neutral chip with the raw text. */
  status?: ChipStatus | string
  /** Custom chip text, e.g. "2 flagged fields". Overrides the status label. */
  label?: string
  /** Custom tone; defaults to the status's tone (or neutral). */
  tone?: ChipTone
  /** Custom icon; `null` hides it (only when the text alone is clear). */
  icon?: LucideIcon | null
}

/**
 * Pill chip that always writes the status in words (icon + text), so color is never the only signal.
 * Use `status` for job/row states, or `label` + `tone` for one-off chips.
 */
export function StatusChip({ status, label, tone, icon, className, ...props }: StatusChipProps) {
  const known = status ? resolve(status) : undefined
  const spec = known ? STATUSES[known] : undefined
  const text = label ?? spec?.label ?? humanize(status ?? '')
  const Icon = icon === null ? null : (icon ?? spec?.icon)
  return (
    <span
      className={cn(
        'inline-flex h-[22px] items-center gap-[5px] whitespace-nowrap rounded-full border border-transparent px-2',
        'text-xs font-medium',
        TONES[tone ?? spec?.tone ?? 'neutral'],
        className,
      )}
      {...props}
    >
      {Icon ? (
        <Icon
          aria-hidden="true"
          className={cn('h-3 w-3 shrink-0', spec?.spin && !icon && 'motion-safe:animate-spin')}
        />
      ) : null}
      {text}
    </span>
  )
}

function humanize(value: string): string {
  const text = value.replace(/[_-]+/g, ' ').trim()
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : 'Unknown'
}
