import { cn } from '@/lib/utils'

export interface ModelMetrics {
  model: string
  kind: 'local' | 'api' | 'run'
  docs: number
  micro_f1: number
  valid_json: number
  latency_ms: number
  latency_p95_ms: number
  throughput_per_min: number
  cost_per_1k: number
  per_field: Record<string, { tp: number; pred: number; gold: number; precision: number; recall: number; f1: number }>
  by_type: Record<string, { tp: number; pred: number; gold: number; precision: number; recall: number; f1: number }>
  delta_vs_base: Record<string, number> | null
  delta_vs_claude: Record<string, number> | null
}

/** Series token per model kind: base = slate, Claude = amber, trained run = cobalt. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with the chart
export const SERIES_VAR: Record<ModelMetrics['kind'], string> = {
  local: '--series-base',
  api: '--series-claude',
  run: '--series-trained',
}

type Column = {
  key: string
  label: string
  value: (m: ModelMetrics) => number
  format: (v: number) => string
  better: 'high' | 'low'
}

const COLUMNS: Column[] = [
  { key: 'f1', label: 'Micro-F1', value: (m) => m.micro_f1, format: (v) => v.toFixed(3), better: 'high' },
  { key: 'valid', label: 'Valid JSON', value: (m) => m.valid_json, format: (v) => `${(v * 100).toFixed(1)}%`, better: 'high' },
  { key: 'lat', label: 'Latency mean', value: (m) => m.latency_ms, format: (v) => `${(v / 1000).toFixed(2)} s`, better: 'low' },
  { key: 'p95', label: 'P95', value: (m) => m.latency_p95_ms, format: (v) => `${(v / 1000).toFixed(2)} s`, better: 'low' },
  { key: 'thr', label: 'Docs / min', value: (m) => m.throughput_per_min, format: (v) => v.toFixed(1), better: 'high' },
  { key: 'cost', label: 'Cost / 1k docs', value: (m) => m.cost_per_1k, format: (v) => `$${v.toFixed(2)}`, better: 'low' },
]

const MINUS = '−'

function signed(v: number, digits: number, suffix = ''): string {
  const text = Math.abs(v).toFixed(digits)
  if (Number(text) === 0) return `0${suffix}`
  return `${v > 0 ? '+' : MINUS}${text}${suffix}`
}

function deltaClass(v: number | null, betterHigh: boolean): string {
  if (v === null || Math.abs(v) < 1e-9) return ''
  return v > 0 === betterHigh ? 'text-success' : 'text-danger'
}

const TH = 'h-9 border-b border-border px-3.5 text-left text-xs font-medium text-muted-foreground whitespace-nowrap'
const TD = 'border-b border-border px-3.5 py-2.5 align-middle'
const NUM = 'text-right whitespace-nowrap tabular-nums'

type LeaderboardProps = {
  /** Models in leaderboard order (best micro-F1 first). */
  models: ModelMetrics[]
  baseModel: string | null
  claudeModel: string | null
  docs: number
}

/**
 * Leaderboard: the best value in each column gets the accent wash, bold text and a written "best" marker
 * (never color alone); Δ columns are signed and colored.
 */
export function Leaderboard({ models, baseModel, claudeModel, docs }: LeaderboardProps) {
  const best = new Map<string, number>()
  for (const col of COLUMNS) {
    const values = models.map(col.value)
    best.set(col.key, col.better === 'high' ? Math.max(...values) : Math.min(...values))
  }
  const claude = models.find((m) => m.model === claudeModel)
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="px-3.5 pb-2 pt-3 text-left text-sm text-muted-foreground [caption-side:top]">
          {docs.toLocaleString()} test docs · best value per column marked “best”
        </caption>
        <thead>
          <tr>
            <th scope="col" className={cn(TH, 'sticky left-0 z-[1] bg-card')}>
              Model
            </th>
            <th scope="col" className={cn(TH, 'text-right')}>
              Micro-F1
            </th>
            <th scope="col" className={cn(TH, 'text-right')}>
              Δ vs base
            </th>
            {COLUMNS.slice(1).map((c) => (
              <th key={c.key} scope="col" className={cn(TH, 'text-right')}>
                {c.label}
              </th>
            ))}
            <th scope="col" className={cn(TH, 'text-right')}>
              Δ cost vs Claude
            </th>
          </tr>
        </thead>
        <tbody>
          {models.map((m) => {
            const dBase = m.model === baseModel ? null : (m.delta_vs_base?.micro_f1 ?? null)
            const dCost = claude && m.model !== claude.model && claude.cost_per_1k > 0 ? ((m.cost_per_1k - claude.cost_per_1k) / claude.cost_per_1k) * 100 : null
            const cell = (col: Column) => {
              const v = col.value(m)
              const isBest = models.length > 1 && Math.abs(v - (best.get(col.key) ?? NaN)) < 1e-9
              return (
                <td
                  key={col.key}
                  data-best={isBest || undefined}
                  className={cn(TD, NUM, 'font-display font-[650] stretch-106', isBest && 'bg-accent text-accent-foreground')}
                >
                  {col.format(v)}
                  {isBest ? (
                    <span className="ml-[5px] inline-block rounded-[4px] border border-current px-1 py-px align-[1px] font-sans text-[10px] font-semibold">
                      best
                    </span>
                  ) : null}
                </td>
              )
            }
            return (
              <tr key={m.model}>
                <th scope="row" className={cn(TD, 'sticky left-0 z-[1] whitespace-nowrap bg-card text-left font-medium')}>
                  <span
                    aria-hidden="true"
                    className="mr-[7px] inline-block size-2 rounded-[2px]"
                    style={{ background: `hsl(var(${SERIES_VAR[m.kind]}))` }}
                  />
                  {m.model}
                </th>
                {cell(COLUMNS[0])}
                <td className={cn(TD, NUM, deltaClass(dBase, true))}>{dBase === null ? '—' : signed(dBase, 3)}</td>
                {COLUMNS.slice(1).map(cell)}
                <td className={cn(TD, NUM, deltaClass(dCost, false))}>{dCost === null ? '—' : signed(dCost, 0, '%')}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
