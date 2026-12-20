import { Check } from 'lucide-react'

import { StatusChip } from '@/components/StatusChip'
import { cn } from '@/lib/utils'

export interface InvalidEntry {
  row?: number | null
  image?: string | null
  reason?: string | null
  split?: string | null
}

export interface SplitStat {
  total: number
  labeled: number
  unlabeled: number
  invalid: number
  verified: number
  verified_pct?: number
}

const TH = 'h-9 border-b border-border px-4 max-[700px]:px-2.5 text-left text-xs font-medium text-muted-foreground whitespace-nowrap'
const TD = 'border-b border-border px-4 py-2.5 max-[700px]:px-2.5 max-[700px]:py-[9px] align-top text-sm'
const N = 'text-right tabular-nums'

/** Invalid rows of an import report: row number, image, reason and split. Invalid rows never block saving. */
export function ValidationReportTable({ invalid, className }: { invalid: InvalidEntry[]; className?: string }) {
  if (invalid.length === 0) {
    return (
      <p className={cn('m-0 flex items-center gap-1.5 px-5 py-4 text-sm text-success', className)}>
        <Check className="size-4" aria-hidden="true" />
        Every row passed validation.
      </p>
    )
  }
  return (
    <div className={cn('overflow-x-auto', className)}>
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th scope="col" className={cn(TH, N)}>
              Row
            </th>
            <th scope="col" className={TH}>
              Image
            </th>
            <th scope="col" className={TH}>
              Reason
            </th>
            <th scope="col" className={TH}>
              Split
            </th>
          </tr>
        </thead>
        <tbody>
          {invalid.map((entry, i) => (
            <tr key={`${entry.row ?? 'x'}-${entry.image ?? i}-${i}`}>
              <td className={cn(TD, N)}>{entry.row ?? '—'}</td>
              <td className={cn(TD, 'font-mono text-[12.5px]')}>{entry.image ? `images/${entry.image}` : '—'}</td>
              <td className={TD}>{entry.reason ?? 'Invalid row'}</td>
              <td className={TD}>{entry.split ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const SPLIT_LABELS: Record<string, string> = { train: 'Train', val: 'Validation', test: 'Test' }

/** Per-split counts for the detail page: rows, valid, invalid, verified and a status chip. */
export function SplitStatsTable({ stats }: { stats: Record<string, SplitStat> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th scope="col" className={TH}>
              Split
            </th>
            <th scope="col" className={cn(TH, N)}>
              Rows
            </th>
            <th scope="col" className={cn(TH, N)}>
              Valid
            </th>
            <th scope="col" className={cn(TH, N)}>
              Invalid
            </th>
            <th scope="col" className={cn(TH, N)}>
              Verified
            </th>
            <th scope="col" className={TH}>
              Status
            </th>
          </tr>
        </thead>
        <tbody>
          {(['train', 'val', 'test'] as const).map((split) => {
            const s = stats[split] ?? { total: 0, labeled: 0, unlabeled: 0, invalid: 0, verified: 0 }
            return (
              <tr key={split}>
                <td className={TD}>{SPLIT_LABELS[split]}</td>
                <td className={cn(TD, N)}>{s.total.toLocaleString()}</td>
                <td className={cn(TD, N)}>{s.labeled.toLocaleString()}</td>
                <td className={cn(TD, N, s.invalid > 0 && 'text-danger')}>{s.invalid.toLocaleString()}</td>
                <td className={cn(TD, N)}>{s.verified.toLocaleString()}</td>
                <td className={TD}>
                  {split === 'test' ? (
                    <StatusChip status="locked" />
                  ) : s.invalid > 0 ? (
                    <StatusChip tone="warning" status="unverified" label={`${s.invalid} invalid`} />
                  ) : s.unlabeled > 0 && s.labeled === 0 ? (
                    <StatusChip tone="info" label="Images only" icon={null} />
                  ) : (
                    <StatusChip tone="success" status="done" label="Ready" />
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
