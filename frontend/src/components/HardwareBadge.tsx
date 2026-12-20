import { Cpu } from 'lucide-react'

import { cn } from '@/lib/utils'
import { formatMemory, useSystem } from '@/lib/system'

const Sep = ({ className }: { className?: string }) => (
  <span className={cn('h-3.5 w-px bg-border', className)} aria-hidden="true" />
)

/** Chip · memory · Idle/Training from GET /api/system. Status is always written out, never color alone. */
export function HardwareBadge() {
  const { data, isError, isPending } = useSystem()
  const base =
    'inline-flex h-[30px] items-center gap-2.5 whitespace-nowrap rounded-full border border-border bg-card px-2.5 text-sm text-muted-foreground shadow-control'

  if (isPending) {
    return (
      <div className={base} role="status" aria-busy="true" data-testid="hardware-badge">
        <Cpu className="size-3.5" aria-hidden="true" />
        Detecting hardware
      </div>
    )
  }
  if (isError || !data) {
    return (
      <div className={base} role="status" data-testid="hardware-badge">
        <Cpu className="size-3.5" aria-hidden="true" />
        <span className="inline-block size-[7px] rounded-full bg-danger" aria-hidden="true" />
        Server not reachable
      </div>
    )
  }

  const busy = data.busy === 'training'
  const memory = formatMemory(data.memory_gb)
  return (
    <div
      className={base}
      role="status"
      aria-label={`Hardware: ${data.chip}, ${memory} unified memory, ${busy ? 'training' : 'idle'}`}
      data-testid="hardware-badge"
    >
      <Cpu className="size-3.5" aria-hidden="true" />
      <b className="font-medium text-foreground">{data.chip}</b>
      <Sep className="max-[700px]:hidden" />
      <span className="tabular max-[700px]:hidden">
        <b className="font-medium text-foreground">{memory}</b> unified
      </span>
      <Sep />
      <span
        className={cn('inline-block size-[7px] rounded-full', busy ? 'bg-primary' : 'bg-success')}
        aria-hidden="true"
      />
      <span>{busy ? 'Training' : 'Idle'}</span>
    </div>
  )
}
