/* eslint-disable react-refresh/only-export-components -- pages export a `route` object for discovery (lib/pages.ts) */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, Lock, Play } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'

import { PageHead } from '@/components/AppShell'
import { EmptyState } from '@/components/EmptyState'
import { ErrorState } from '@/components/ErrorState'
import { FieldF1Chart } from '@/components/FieldF1Chart'
import { GatesBanner, type GatesResult } from '@/components/GatesBanner'
import { JsonDiff } from '@/components/JsonDiff'
import { Leaderboard, SERIES_VAR, type ModelMetrics } from '@/components/Leaderboard'
import { ModelPicker } from '@/components/ModelPicker'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ApiError, request } from '@/lib/api'
import type { PageRoute } from '@/lib/pages'
import { useEventStream } from '@/lib/sse'
import { useDatasets, useModels } from '@/lib/system'

/* Local shapes of the evals API (backend/app/api/evals.py, core/evaluate.py build_metrics). */
interface EvalMetrics {
  eval_id: string
  dataset_id: string
  seed: number
  finished_at: string
  schema_fields: string[]
  field_types: Record<string, string>
  base_model: string | null
  claude_model: string | null
  models: Record<string, ModelMetrics>
  leaderboard: { model: string; micro_f1: number }[]
  gates: GatesResult | null
  gates_passed: boolean | null
}

interface EvalOut {
  id: string
  dataset_id: string
  model_ids: string[]
  status: string
  created_at: string
  job_id: string | null
  gates_passed: boolean | null
  metrics: EvalMetrics | null
}

interface Sample {
  model: string
  row_id: string
  image: string
  image_url: string
  gold: unknown
  pred: unknown
  raw: string
  valid: boolean
  f1: number
}

const TYPE_ORDER = ['text', 'number', 'date', 'list item', 'other']

function SetupCard({
  datasetId,
  onDataset,
  models,
  onModels,
  onRun,
  running,
  blocked,
}: {
  datasetId: string
  onDataset: (id: string) => void
  models: string[]
  onModels: (ids: string[]) => void
  onRun: () => void
  running: boolean
  blocked: { message: string; count: number } | null
}) {
  const datasets = useDatasets()
  const disabledReason = !datasetId ? 'Pick a dataset first.' : models.length === 0 ? 'Pick at least one model.' : null
  return (
    <Card className="grid gap-3.5 p-5">
      <div className="grid grid-cols-[200px_minmax(0,1fr)_auto] items-end gap-3.5 max-[900px]:grid-cols-1 [&>*]:min-w-0">
        <div className="grid gap-1.5">
          <Label htmlFor="eval-dataset">Dataset · test split</Label>
          <Select value={datasetId} onValueChange={onDataset} disabled={datasets.isPending}>
            <SelectTrigger id="eval-dataset" className="w-full min-w-0 [&>span]:truncate">
              <SelectValue placeholder={datasets.isPending ? 'Loading…' : 'Pick a dataset'} />
            </SelectTrigger>
            <SelectContent>
              {(datasets.data ?? []).map((d) => (
                <SelectItem key={d.id} value={d.id}>
                  {d.name} ({d.stats.test.total} test)
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <ModelPicker label="Models (up to 3)" showLabel mode="multi" max={3} value={models} onChange={onModels} />
        <div className="grid gap-1">
          <Button
            onClick={onRun}
            disabled={Boolean(disabledReason) || Boolean(blocked) || running}
            loading={running}
            aria-describedby={blocked ? 'eval-blocked' : disabledReason ? 'eval-why' : undefined}
          >
            {running ? (
              'Evaluating…'
            ) : (
              <>
                <Play className="size-[13px]" aria-hidden="true" />
                Run evaluation
              </>
            )}
          </Button>
          {disabledReason && !running ? (
            <span id="eval-why" className="text-xs text-muted-foreground">
              {disabledReason}
            </span>
          ) : null}
        </div>
      </div>
      {blocked ? (
        <div
          id="eval-blocked"
          role="alert"
          className="grid grid-cols-[auto_1fr_auto] items-start gap-3 rounded-lg border border-warning/35 bg-warning-soft px-3 py-2.5"
        >
          <Lock className="mt-0.5 size-4 text-warning" aria-hidden="true" />
          <div>
            <h4 className="m-0 mb-0.5 text-sm font-semibold">
              {blocked.count ? `Evaluation is blocked: ${blocked.count} test rows are not verified` : 'Evaluation is blocked'}
            </h4>
            <p className="m-0 text-sm">{blocked.message}</p>
          </div>
          {blocked.count ? (
            <Button asChild variant="outline" size="sm">
              <Link to="/review">Review {blocked.count} rows</Link>
            </Button>
          ) : (
            <span />
          )}
        </div>
      ) : null}
    </Card>
  )
}

function ProgressCard({ ev, datasetName, onCancel }: { ev: EvalOut; datasetName: string; onCancel: () => void }) {
  const [progress, setProgress] = useState<{ done: number; total: number }>({ done: 0, total: 0 })
  useEventStream(ev.id ? `/api/evals/${ev.id}/events` : null, {
    onEvent: (e) => {
      if (e.type === 'progress' && typeof e.done === 'number' && typeof e.total === 'number') {
        setProgress({ done: e.done, total: e.total })
      }
    },
  })
  const models = useModels()
  const n = ev.model_ids.length
  const per = progress.total ? progress.total / n : 0
  return (
    <Card className="mt-4 grid gap-3.5 p-5" aria-live="polite">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 font-display text-[1.0625rem] font-[650] tracking-[-0.012em] stretch-106">
          Evaluating on {datasetName}
          {per ? ` · ${per} test docs` : ''}
        </h3>
        <Button variant="danger" size="sm" onClick={onCancel}>
          Cancel
        </Button>
      </div>
      {ev.model_ids.map((id, i) => {
        const done = per ? Math.max(0, Math.min(per, progress.done - i * per)) : 0
        const pct = per ? Math.round((done / per) * 100) : 0
        const kind = models.data?.find((m) => m.id === id)?.kind ?? (id === 'claude' ? 'api' : id.startsWith('run:') ? 'run' : 'local')
        const label = done >= per && per ? 'Done' : done > 0 ? `${done} of ${per}` : 'Waiting'
        return (
          <div key={id} className="grid grid-cols-[180px_1fr_90px] items-center gap-3 max-[700px]:grid-cols-[1fr_70px]">
            <span className="flex items-center gap-[7px] truncate text-sm max-[700px]:col-span-2">
              <span aria-hidden="true" className="inline-block size-2 shrink-0 rounded-[2px]" style={{ background: `hsl(var(${SERIES_VAR[kind]}))` }} />
              {id}
            </span>
            <Progress value={pct} tone={pct === 100 ? 'success' : 'primary'} aria-label={`${id} progress`} />
            <span className="text-right text-sm text-muted-foreground tabular-nums">{label}</span>
          </div>
        )
      })}
      <div className="text-xs text-muted-foreground tabular-nums">
        Overall {progress.done} of {progress.total || '…'} predictions · results appear when all models finish
      </div>
    </Card>
  )
}

function WorstSamples({ ev, models }: { ev: EvalOut; models: ModelMetrics[] }) {
  const preferred = models.find((m) => m.kind === 'run') ?? models[models.length - 1]
  const [model, setModel] = useState(preferred?.model ?? '')
  const samples = useQuery({
    queryKey: ['eval-samples', ev.id, model],
    queryFn: ({ signal }) =>
      request<Sample[]>('get', `/api/evals/${ev.id}/samples?sort=worst&limit=5&model=${encodeURIComponent(model)}`, { signal }),
    enabled: Boolean(model),
  })
  return (
    <section className="grid gap-2.5" aria-labelledby="worst-title">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="worst-title" className="m-0 font-display text-xl font-bold stretch-110">
          5 worst samples
        </h3>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-muted-foreground">Lowest per-document F1 for {model} · gold vs prediction</span>
          {models.length > 1 ? (
            <Tabs value={model} onValueChange={setModel}>
              <TabsList variant="segmented" aria-label="Model for worst samples">
                {models.map((m) => (
                  <TabsTrigger key={m.model} value={m.model}>
                    {m.model}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          ) : null}
        </div>
      </div>
      {samples.isPending ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(330px,1fr))] gap-3" aria-busy="true" aria-label="Loading worst samples">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-[150px] rounded-lg" />
          ))}
        </div>
      ) : samples.isError ? (
        <Card>
          <ErrorState title="Could not load samples" description={samples.error.message} onRetry={() => void samples.refetch()} />
        </Card>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(330px,1fr))] gap-3 max-[700px]:grid-cols-1">
          {samples.data.map((s) => (
            <Card key={`${s.model}-${s.row_id}`} className="overflow-hidden" data-testid="worst-sample">
              <CardHeader className="py-3">
                <span className="flex min-w-0 items-center gap-2">
                  <span className="truncate font-mono text-[12.5px]">{s.image}</span>
                  <StatusChip tone={s.f1 < 0.999 ? 'danger' : 'success'} label={`F1 ${s.f1.toFixed(2)}`} icon={null} />
                </span>
                <span className="text-sm text-muted-foreground">{s.model}</span>
              </CardHeader>
              <div className="grid grid-cols-[92px_minmax(0,1fr)] gap-3 px-3.5 py-3">
                <a href={s.image_url} target="_blank" rel="noreferrer" className="block self-start rounded-md border border-border bg-muted p-[5px]">
                  <img src={s.image_url} alt={`Document ${s.image}`} loading="lazy" className="block w-full rounded-[3px] shadow-hair" />
                </a>
                <JsonDiff gold={s.gold} pred={s.valid ? s.pred : null} raw={s.raw} />
              </div>
            </Card>
          ))}
        </div>
      )}
    </section>
  )
}

function Results({ ev, datasetName }: { ev: EvalOut; datasetName: string }) {
  const m = ev.metrics!
  const [group, setGroup] = useState<'field' | 'type'>('field')
  const ordered = m.leaderboard.map((r) => m.models[r.model]).filter(Boolean)
  const inPickOrder = ev.model_ids.map((id) => m.models[id]).filter(Boolean)
  const types = TYPE_ORDER.filter((t) => inPickOrder.some((x) => x.by_type[t]))
  const rows = group === 'field' ? m.schema_fields : types
  const docs = ordered[0]?.docs ?? 0
  const finished = new Date(m.finished_at)
  const when = Number.isNaN(finished.getTime())
    ? m.finished_at
    : finished.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  const noDate = !types.includes('date')
  return (
    <div className="mt-4 grid grid-cols-[minmax(0,1fr)] gap-4">
      {m.gates ? <GatesBanner gates={m.gates} /> : null}
      <Card>
        <CardHeader>
          <CardTitle>Leaderboard</CardTitle>
          <span className="text-sm text-muted-foreground">
            eval {ev.id} · {datasetName} · {when} · seed {m.seed}
          </span>
        </CardHeader>
        <Leaderboard models={ordered} baseModel={m.base_model} claudeModel={m.claude_model} docs={docs} />
      </Card>
      <Card>
        <CardHeader>
          <Tabs value={group} onValueChange={(v) => setGroup(v as 'field' | 'type')}>
            <TabsList aria-label="Group F1 by" className="border-0">
              <TabsTrigger value="field">By field</TabsTrigger>
              <TabsTrigger value="type">By field type</TabsTrigger>
            </TabsList>
          </Tabs>
          <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
            {inPickOrder.map((x) => (
              <span key={x.model} className="inline-flex items-center gap-[5px]">
                <i className="inline-block size-2 rounded-[2px]" style={{ background: `hsl(var(${SERIES_VAR[x.kind]}))` }} />
                {x.model}
              </span>
            ))}
          </div>
        </CardHeader>
        <CardContent>
          <FieldF1Chart models={inPickOrder} rows={rows} group={group} />
          {group === 'type' && noDate ? (
            <p className="m-0 mt-2 text-xs text-muted-foreground">No date fields in this schema, so the date group is not shown.</p>
          ) : null}
        </CardContent>
        <div className="overflow-x-auto border-t border-border">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>
                <th scope="col" className="sticky left-0 h-9 border-b border-border bg-card px-3.5 text-left text-xs font-medium text-muted-foreground">
                  {group === 'type' ? 'Type' : 'Field'}
                </th>
                {inPickOrder.map((x) => (
                  <th key={x.model} scope="col" className="h-9 whitespace-nowrap border-b border-border px-3.5 text-right text-xs font-medium text-muted-foreground">
                    {x.model} P / R / F1
                  </th>
                ))}
                <th scope="col" className="h-9 whitespace-nowrap border-b border-border px-3.5 text-right text-xs font-medium text-muted-foreground">
                  Gold count
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const pick = (x: ModelMetrics) => (group === 'field' ? x.per_field : x.by_type)[row]
                return (
                  <tr key={row}>
                    <th scope="row" className="sticky left-0 whitespace-nowrap border-b border-border bg-card px-3.5 py-2.5 text-left font-mono text-[12.5px] font-normal">
                      {row}
                    </th>
                    {inPickOrder.map((x) => {
                      const s = pick(x)
                      return (
                        <td key={x.model} className="whitespace-nowrap border-b border-border px-3.5 py-2.5 text-right tabular-nums">
                          {s ? (
                            <>
                              {s.precision.toFixed(2)} / {s.recall.toFixed(2)} / <b>{s.f1.toFixed(2)}</b>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                      )
                    })}
                    <td className="border-b border-border px-3.5 py-2.5 text-right tabular-nums">{inPickOrder[0] ? (pick(inPickOrder[0])?.gold ?? 0) : 0}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Card>
      <WorstSamples ev={ev} models={inPickOrder} />
    </div>
  )
}

function EvaluatePage() {
  const queryClient = useQueryClient()
  const datasets = useDatasets()
  const models = useModels()
  const [datasetId, setDatasetId] = useState('')
  const [picked, setPicked] = useState<string[] | null>(null)
  const [evalId, setEvalId] = useState<string | null>(null)
  const [blocked, setBlocked] = useState<{ message: string; count: number } | null>(null)

  // Defaults: the first dataset, and base + Claude when they are available.
  useEffect(() => {
    if (!datasetId && datasets.data?.length) setDatasetId(datasets.data[0].id)
  }, [datasets.data, datasetId])
  const defaultModels = useMemo(
    () =>
      (models.data ?? [])
        .filter((m) => m.available && ((m as typeof m & { default_base?: boolean }).default_base || m.kind === 'api'))
        .map((m) => m.id)
        .slice(0, 3),
    [models.data],
  )
  const selected = picked ?? defaultModels

  // The latest eval is shown when the page opens.
  const history = useQuery({
    queryKey: ['evals'],
    queryFn: ({ signal }) => request<EvalOut[]>('get', '/api/evals', { signal }),
  })
  const currentId = evalId ?? history.data?.[0]?.id ?? null
  const current = useQuery({
    queryKey: ['eval', currentId],
    queryFn: ({ signal }) => request<EvalOut>('get', `/api/evals/${currentId}`, { signal }),
    enabled: Boolean(currentId),
    refetchInterval: (q) => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 1000 : false),
  })

  const run = useMutation({
    mutationFn: () =>
      request<{ eval_id: string; job_id: string }>('post', '/api/evals', { body: { dataset_id: datasetId, model_ids: selected } }),
    onSuccess: (res) => {
      setBlocked(null)
      setEvalId(res.eval_id)
      void queryClient.invalidateQueries({ queryKey: ['evals'] })
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        const count = Number((err.detail as { count?: number } | undefined)?.count ?? 0)
        setBlocked({ message: count ? 'Claude-labelled test rows must be checked by a person before they can score a model.' : err.message, count })
        return
      }
      toast.error('Could not start the evaluation', { description: err.message })
    },
  })

  const cancel = useMutation({
    mutationFn: (jobId: string) => request('post', `/api/jobs/${jobId}/cancel`),
    onSuccess: () => {
      toast.success('Evaluation cancelled')
      void queryClient.invalidateQueries({ queryKey: ['eval', currentId] })
    },
    onError: (err) => toast.error('Could not cancel', { description: err.message }),
  })

  const ev = current.data
  const live = ev && ['queued', 'running'].includes(ev.status)
  const done = ev?.status === 'done' && ev.metrics
  useEffect(() => {
    if (ev?.status === 'done' && evalId === ev.id) toast.success('Evaluation finished', { description: `eval ${ev.id} · ${ev.model_ids.join(', ')}` })
    if (ev?.status === 'failed' && evalId === ev.id) toast.error('Evaluation failed', { description: `eval ${ev.id}` })
  }, [ev?.status, ev?.id, ev?.model_ids, evalId])

  const datasetName = (id: string) => datasets.data?.find((d) => d.id === id)?.name ?? id

  const actions = done ? (
    <>
      <Button asChild variant="outline">
        <a href={`/api/evals/${ev.id}/chart.png`} target="_blank" rel="noreferrer">
          <Download className="size-[15px]" aria-hidden="true" />
          chart.png
        </a>
      </Button>
      <Button asChild>
        <a
          href={`/api/evals/${ev.id}/report`}
          download={`eval-${ev.id}-report.md`}
          onClick={() => toast.success('report.md downloaded', { description: `data/reports/${ev.id}/report.md` })}
        >
          <Download className="size-[15px]" aria-hidden="true" />
          Export report.md
        </a>
      </Button>
    </>
  ) : undefined

  let body
  if (history.isPending || (currentId && current.isPending)) {
    body = <Skeleton className="mt-4 h-[180px] rounded-lg" />
  } else if (history.isError || current.isError) {
    const err = (history.error ?? current.error) as Error
    body = (
      <Card className="mt-4">
        <ErrorState
          title="Could not load evaluations"
          description={`${err.message} Check that python run.py is still running, then retry.`}
          onRetry={() => {
            void history.refetch()
            void current.refetch()
          }}
          details={err.message}
        />
      </Card>
    )
  } else if (!ev) {
    body = (
      <Card className="mt-4">
        <EmptyState
          title="No evaluations yet"
          description="Pick base and Claude and run your first baseline. It works before any training run exists; add a trained run later to compare all three."
        />
      </Card>
    )
  } else if (live) {
    body = (
      <>
        <ProgressCard key={ev.id} ev={ev} datasetName={datasetName(ev.dataset_id)} onCancel={() => ev.job_id && cancel.mutate(ev.job_id)} />
        <Skeleton className="mt-4 h-[180px] rounded-lg" />
      </>
    )
  } else if (ev.status === 'failed' || ev.status === 'cancelled' || !done) {
    body = (
      <Card className="mt-4">
        <ErrorState
          title={`Evaluation ${ev.id} ${ev.status === 'cancelled' ? 'was cancelled' : 'failed'}`}
          description={
            ev.status === 'cancelled'
              ? 'No report was written. Run it again when you are ready.'
              : 'The job stopped before writing its report. The server log has the cause; retry with the same models.'
          }
          onRetry={() => run.mutate()}
          retryLabel="Run again"
          retrying={run.isPending}
          details={`eval ${ev.id} · status ${ev.status} · models ${ev.model_ids.join(', ')}`}
        />
      </Card>
    )
  } else {
    body = <Results key={ev.id} ev={ev} datasetName={datasetName(ev.dataset_id)} />
  }

  return (
    <>
      <PageHead
        title="Evaluate"
        description="Score up to 3 models on the locked test split: per-field precision, recall and F1, valid JSON, latency and cost."
        actions={actions}
      />
      <SetupCard
        datasetId={datasetId}
        onDataset={(id) => {
          setDatasetId(id)
          setBlocked(null)
        }}
        models={selected}
        onModels={setPicked}
        onRun={() => run.mutate()}
        running={run.isPending || Boolean(live)}
        blocked={blocked}
      />
      {body}
    </>
  )
}

export const route: PageRoute = { path: '/evaluate', Component: EvaluatePage }
