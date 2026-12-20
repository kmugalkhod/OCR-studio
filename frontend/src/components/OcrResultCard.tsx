import { CircleX, Copy, TriangleAlert } from 'lucide-react'
import { toast } from 'sonner'

import { ErrorState } from '@/components/ErrorState'
import { JsonViewer } from '@/components/JsonViewer'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

/** POST /api/ocr response (FR-21). `tokens` is {input, output, total}. */
export interface OcrResult {
  fields: Record<string, unknown> | null
  raw: string
  valid: boolean
  errors: string[]
  repaired?: boolean
  latency_ms: number
  tokens: { input: number; output: number; total: number }
  model: string
  cost_usd?: number | null
  page?: number | null
}

export type ModelKind = 'local' | 'api' | 'run'

const SERIES: Record<ModelKind, string> = {
  local: 'bg-series-base',
  api: 'bg-series-claude',
  run: 'bg-series-trained',
}

const int = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

type OcrResultCardProps = {
  modelLabel: string
  kind: ModelKind
  state:
    | { status: 'running' }
    | { status: 'done'; result: OcrResult }
    | { status: 'error'; title: string; message: string; details?: string }
  onRetry?: () => void
  /** Smaller paddings for compare columns. */
  compact?: boolean
}

function ResultMeta({ result, onCopy }: { result: OcrResult; onCopy?: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3.5 text-sm text-muted-foreground" data-testid="result-meta">
      <span>
        Latency <b className="font-semibold tabular text-foreground">{int.format(result.latency_ms)} ms</b>
      </span>
      <span>
        Tokens{' '}
        <b className="font-semibold tabular text-foreground">
          {int.format(result.tokens.input)} in · {int.format(result.tokens.output)} out
        </b>
      </span>
      {onCopy && (
        <Button variant="ghost" size="sm" className="ml-auto" onClick={onCopy}>
          <Copy className="size-[15px]" aria-hidden="true" />
          Copy JSON
        </Button>
      )}
    </div>
  )
}

/** One model's OCR result: header with the series dot and a status chip, then JSON or raw text, latency and tokens. */
export function OcrResultCard({ modelLabel, kind, state, onRetry, compact = false }: OcrResultCardProps) {
  const chip =
    state.status === 'running' ? (
      <StatusChip status="running" />
    ) : state.status === 'error' ? (
      <StatusChip status="failed" />
    ) : state.result.valid ? (
      <StatusChip status="valid" />
    ) : (
      <StatusChip status="invalid" />
    )

  const copy = async (result: OcrResult) => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(result.fields, null, 2))
      toast.success('JSON copied', { description: modelLabel })
    } catch {
      toast.error('Could not copy', { description: 'The browser blocked clipboard access.' })
    }
  }

  return (
    <Card
      aria-busy={state.status === 'running' || undefined}
      aria-label={`Result from ${modelLabel}`}
      role="region"
      data-testid="ocr-result"
      className="min-w-0"
    >
      <CardHeader className={cn(compact && 'px-4 py-3')}>
        <span className="flex min-w-0 items-center gap-2">
          <span className={cn('inline-block size-2 shrink-0 rounded-[2px]', SERIES[kind])} aria-hidden="true" />
          <b className="truncate font-semibold">{modelLabel}</b>
        </span>
        {chip}
      </CardHeader>
      <CardContent className={cn('grid gap-2.5', compact && 'p-4')}>
        {state.status === 'running' && (
          <>
            {[70, 45, 82, 60, 38, 74, 52].map((w) => (
              <Skeleton key={w} className="h-3" style={{ width: `${w}%` }} />
            ))}
            <p className="m-0 mt-1.5 text-sm text-muted-foreground">
              {kind === 'api' ? 'Calling Claude through the local proxy' : 'Generating on Metal · first run loads the model (~6 s)'}
            </p>
          </>
        )}

        {state.status === 'error' && (
          <ErrorState
            className="px-2 py-8"
            icon={CircleX}
            title={state.title}
            description={state.message}
            onRetry={onRetry}
            details={state.details}
          />
        )}

        {state.status === 'done' && state.result.fields === null && (
          <>
            <div className="flex items-start gap-1.5 text-xs text-danger" role="alert">
              <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
              <span>Could not parse JSON after repair (fences stripped, outermost braces tried). Showing raw output.</span>
            </div>
            <JsonViewer raw={state.result.raw} label={`Raw output from ${modelLabel}`} maxHeight={340} />
            <ResultMeta result={state.result} />
          </>
        )}

        {state.status === 'done' && state.result.fields !== null && (
          <>
            {!state.result.valid && state.result.errors.length > 0 && (
              <div className="grid gap-1 text-xs text-danger" role="alert">
                <span className="flex items-center gap-1.5 font-medium">
                  <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
                  The JSON does not match the schema
                </span>
                <ul className="m-0 list-disc pl-5">
                  {state.result.errors.slice(0, 6).map((e) => (
                    <li key={e} className="font-mono text-[12px]">
                      {e}
                    </li>
                  ))}
                  {state.result.errors.length > 6 && <li>and {state.result.errors.length - 6} more</li>}
                </ul>
              </div>
            )}
            <JsonViewer value={state.result.fields} label={`JSON from ${modelLabel}`} maxHeight={340} />
            <ResultMeta result={state.result} onCopy={() => copy(state.result)} />
          </>
        )}
      </CardContent>
    </Card>
  )
}
