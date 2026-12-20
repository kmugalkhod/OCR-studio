import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Pause, Play, ShieldAlert, Wand2 } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { toast } from 'sonner'

import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { ApiError, request } from '@/lib/api'
import { useEventStream } from '@/lib/sse'
import { cn } from '@/lib/utils'

/* Local shapes of the auto-label API (backend/app/api/autolabel.py, jobs.py). */
interface Suggestion {
  schema: Record<string, unknown> | null
  valid: boolean
  errors: string[]
  raw: string
  images: number | string[]
}

interface Estimate {
  docs: number
  passes: number
  est_input_tokens: number
  est_output_tokens: number
  est_cost_usd: number
  est_minutes: number
}

interface JobOut {
  id: string
  status: string
  progress: { done?: number; total?: number; cost_usd?: number; skipped?: string[] }
  error: string | null
}

export interface PanelDataset {
  id: string
  name: string
  schema: Record<string, unknown>
  fields: unknown[]
  labeled: number
  unlabeled: number
  total: number
}

const jobKey = (datasetId: string) => `ocr-studio-autolabel-${datasetId}`
const schemaKey = (datasetId: string) => `ocr-studio-schema-ok-${datasetId}`

function money(v: number): string {
  return `$${v.toFixed(2)}`
}

function tokens(v: number): string {
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)} M`
  if (v >= 1e3) return `${Math.round(v / 1e3)} k`
  return String(v)
}

function Step({ state, n, title, children }: { state: 'done' | 'current' | 'todo'; n: number; title: ReactNode; children?: ReactNode }) {
  return (
    <div className="grid grid-cols-[28px_minmax(0,1fr)] gap-3 border-b border-border py-3.5 last:border-b-0">
      <span
        className={cn(
          'grid size-6 place-items-center rounded-full border text-xs font-semibold',
          state === 'done' && 'border-success bg-success text-card',
          state === 'current' && 'border-primary bg-primary text-primary-foreground',
          state === 'todo' && 'border-input bg-card text-muted-foreground',
        )}
        aria-hidden="true"
      >
        {state === 'done' ? <Check className="size-[13px]" /> : n}
      </span>
      <div className="grid min-w-0 gap-2">
        <h4 className="m-0 text-sm font-semibold">
          {title}
          <span className="sr-only">{state === 'done' ? ' (done)' : state === 'current' ? ' (current step)' : ''}</span>
        </h4>
        {children}
      </div>
    </div>
  )
}

function Kv({ rows }: { rows: [ReactNode, ReactNode, boolean?][] }) {
  return (
    <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3.5 gap-y-1 text-sm">
      {rows.map(([k, v, strong], i) => (
        <div key={i} className="contents">
          <dt className={cn('text-muted-foreground', strong && 'font-semibold text-foreground')}>{k}</dt>
          <dd className={cn('m-0 text-right font-semibold tabular-nums', strong && 'text-md')}>{v}</dd>
        </div>
      ))}
    </dl>
  )
}

/**
 * Auto-label with Claude in three steps: schema (suggest, edit, save), estimate and confirm, then the job with
 * live progress and cost over SSE, plus pause, resume and cancel.
 */
export function AutoLabelPanel({ dataset }: { dataset: PanelDataset }) {
  const queryClient = useQueryClient()
  // An images-only set starts with the default template, so the schema counts as chosen only once it was
  // suggested and saved, explicitly kept, or rows already have labels.
  const [confirmed, setConfirmed] = useState(() => localStorage.getItem(schemaKey(dataset.id)) === '1')
  const hasSchema = dataset.fields.length > 0 && (confirmed || dataset.labeled > 0 || dataset.unlabeled === 0)
  const [schemaText, setSchemaText] = useState<string | null>(null)
  const [estimate, setEstimate] = useState<Estimate | null>(null)
  const [jobId, setJobId] = useState<string | null>(() => localStorage.getItem(jobKey(dataset.id)))
  const [live, setLive] = useState<{ done: number; total: number; cost: number; flagged: number; skipped: number } | null>(null)

  useEffect(() => {
    setJobId(localStorage.getItem(jobKey(dataset.id)))
    setConfirmed(localStorage.getItem(schemaKey(dataset.id)) === '1')
    setSchemaText(null)
    setEstimate(null)
    setLive(null)
  }, [dataset.id])

  const refreshDataset = () => {
    void queryClient.invalidateQueries({ queryKey: ['review-dataset', dataset.id] })
    void queryClient.invalidateQueries({ queryKey: ['review-queue', dataset.id] })
    void queryClient.invalidateQueries({ queryKey: ['datasets'] })
  }

  const job = useQuery({
    queryKey: ['job', jobId],
    queryFn: ({ signal }) => request<JobOut>('get', `/api/jobs/${jobId}`, { signal }),
    enabled: Boolean(jobId),
    refetchInterval: (q) => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 1000 : false),
    retry: false,
  })
  const status = job.data?.status
  const jobLive = status === 'running' || status === 'queued'

  useEventStream(jobId && jobLive ? `/api/jobs/${jobId}/events` : null, {
    onEvent: (e) => {
      if (e.type !== 'progress') return
      setLive((prev) => ({
        done: Number(e.done ?? prev?.done ?? 0),
        total: Number(e.total ?? prev?.total ?? 0),
        cost: Number(e.cost_usd ?? prev?.cost ?? 0),
        flagged: (prev?.flagged ?? 0) + (Number(e.flagged ?? 0) > 0 ? 1 : 0),
        skipped: Array.isArray(e.skipped) ? e.skipped.length : (prev?.skipped ?? 0),
      }))
      if (e.row_id) refreshDataset()
    },
  })

  useEffect(() => {
    if (status && ['done', 'failed', 'cancelled'].includes(status)) {
      refreshDataset()
      if (status === 'done') toast.success('Auto-label finished', { description: `${dataset.name} · ready to review` })
      if (status === 'failed') toast.error('Auto-label failed', { description: job.data?.error ?? 'See the server log.' })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- react to status changes only
  }, [status])

  const suggest = useMutation({
    mutationFn: () => request<Suggestion>('post', `/api/datasets/${dataset.id}/schema/suggest`),
    onSuccess: (s) => {
      setSchemaText(JSON.stringify(s.schema ?? {}, null, 2))
      toast.success('Schema suggested', { description: 'Edit it if needed, then save.' })
    },
    onError: (err) => toast.error('Could not suggest a schema', { description: err.message }),
  })
  const saveSchema = useMutation({
    mutationFn: (schema: unknown) => request('put', `/api/datasets/${dataset.id}/schema`, { body: { schema } }),
    onSuccess: () => {
      localStorage.setItem(schemaKey(dataset.id), '1')
      setConfirmed(true)
      setSchemaText(null)
      setEstimate(null)
      refreshDataset()
      toast.success('Schema saved')
    },
    onError: (err) => toast.error('Schema not saved', { description: err.message }),
  })
  const runEstimate = useMutation({
    mutationFn: () => request<Estimate>('post', `/api/datasets/${dataset.id}/autolabel/estimate`, { body: { scope: 'unlabeled' } }),
    onSuccess: setEstimate,
    onError: (err) => toast.error('Could not estimate', { description: err.message }),
  })
  const start = useMutation({
    mutationFn: () => request<{ job_id: string }>('post', `/api/datasets/${dataset.id}/autolabel`, { body: { scope: 'unlabeled' } }),
    onSuccess: (res) => {
      localStorage.setItem(jobKey(dataset.id), res.job_id)
      setJobId(res.job_id)
      setLive(null)
      toast.success('Auto-label started', { description: `${estimate?.docs ?? ''} rows · ${estimate ? money(estimate.est_cost_usd) : ''}` })
    },
    onError: (err) => toast.error(err instanceof ApiError && err.status === 409 ? 'Nothing to start' : 'Could not start auto-label', { description: err.message }),
  })
  const control = useMutation({
    mutationFn: (action: 'pause' | 'resume' | 'cancel') => request<JobOut>('post', `/api/jobs/${jobId}/${action}`),
    onSuccess: (res, action) => {
      queryClient.setQueryData(['job', jobId], res)
      void job.refetch()
      if (action === 'pause') toast.info('Auto-label paused', { description: `${res.progress.done ?? 0} of ${res.progress.total ?? 0} rows done · ${money(res.progress.cost_usd ?? 0)} spent` })
      if (action === 'resume') toast.success('Auto-label resumed')
      if (action === 'cancel') toast.success('Auto-label cancelled', { description: 'Finished rows are kept.' })
    },
    onError: (err) => toast.error('Could not change the job', { description: err.message }),
  })

  let parsed: { ok: true; value: unknown } | { ok: false; error: string } | null = null
  if (schemaText !== null) {
    try {
      const value = JSON.parse(schemaText)
      parsed = value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length ? { ok: true, value } : { ok: false, error: 'The schema must be a JSON object with at least one field.' }
    } catch (err) {
      parsed = { ok: false, error: (err as Error).message }
    }
  }

  const done = live?.done ?? job.data?.progress.done ?? 0
  const total = live?.total ?? job.data?.progress.total ?? 0
  const cost = live?.cost ?? job.data?.progress.cost_usd ?? 0
  const skipped = live?.skipped ?? job.data?.progress.skipped?.length ?? 0
  const pct = total ? Math.round((done / total) * 100) : 0
  const hasJob = Boolean(jobId && job.data)
  const stage3 = hasJob && status !== 'cancelled'
  const nothingLeft = dataset.unlabeled === 0 && !hasJob

  const schemaStep = (
    <Step state={hasSchema && schemaText === null ? 'done' : 'current'} n={1} title={hasSchema && schemaText === null ? <span className="flex items-center justify-between gap-2">Schema<Button variant="ghost" size="sm" onClick={() => setSchemaText(JSON.stringify(dataset.schema, null, 2))}>Edit</Button></span> : 'Schema'}>
      {schemaText !== null ? (
        <>
          <label htmlFor="al-schema" className="text-sm font-medium">
            Template (JSON)
          </label>
          <textarea
            id="al-schema"
            value={schemaText}
            onChange={(e) => setSchemaText(e.target.value)}
            rows={8}
            spellCheck={false}
            aria-invalid={parsed?.ok === false || undefined}
            aria-describedby="al-schema-status"
            className={cn(
              'w-full resize-y rounded-md border bg-card px-3 py-2.5 font-mono text-[12.5px] leading-[1.6] text-foreground shadow-control',
              'focus-visible:border-ring focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_hsl(var(--ring)/.18)]',
              parsed?.ok === false ? 'border-danger' : 'border-input',
            )}
          />
          <div id="al-schema-status" className={cn('text-xs', parsed?.ok === false ? 'text-danger' : 'text-muted-foreground')}>
            {parsed?.ok === false ? parsed.error : 'Types: text, number, date · lists of objects become list items'}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={!parsed?.ok} loading={saveSchema.isPending} onClick={() => parsed?.ok && saveSchema.mutate(parsed.value)}>
              {saveSchema.isPending ? 'Saving…' : 'Save schema'}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setSchemaText(null)}>
              Discard
            </Button>
          </div>
        </>
      ) : hasSchema ? (
        <div className="text-sm text-muted-foreground">Saved · {dataset.fields.length} fields</div>
      ) : (
        <>
          <div className="text-sm text-muted-foreground">Claude looks at 5 sample images and proposes a JSON template you can edit.</div>
          <Button className="justify-self-start" onClick={() => suggest.mutate()} loading={suggest.isPending}>
            {suggest.isPending ? (
              'Suggesting…'
            ) : (
              <>
                <Wand2 className="size-[15px]" aria-hidden="true" />
                Suggest schema
              </>
            )}
          </Button>
          {dataset.fields.length ? (
            <Button
              variant="ghost"
              size="sm"
              className="justify-self-start"
              onClick={() => {
                localStorage.setItem(schemaKey(dataset.id), '1')
                setConfirmed(true)
              }}
            >
              Keep the current schema · {dataset.fields.length} fields
            </Button>
          ) : null}
        </>
      )}
    </Step>
  )

  let estimateStep: ReactNode
  if (stage3) {
    estimateStep = (
      <Step state="done" n={2} title="Estimate confirmed">
        <div className="text-sm text-muted-foreground tabular-nums">
          {total} docs{estimate ? ` · estimated ${money(estimate.est_cost_usd)} · ~${Math.ceil(estimate.est_minutes)} min` : ''}
        </div>
      </Step>
    )
  } else if (!hasSchema || nothingLeft) {
    estimateStep = <Step state={nothingLeft && hasSchema ? 'done' : 'todo'} n={2} title="Estimate and confirm">{nothingLeft && hasSchema ? <div className="text-sm text-muted-foreground">Every row already has labels.</div> : null}</Step>
  } else {
    estimateStep = (
      <Step state="current" n={2} title="Estimate and confirm">
        <div className="text-sm text-muted-foreground">Each row is labelled twice (temperature 0 and 0.7). Fields that disagree are flagged for review.</div>
        {estimate ? (
          <>
            <Kv
              rows={[
                ['Docs to label', estimate.docs.toLocaleString()],
                [`Input tokens (×${estimate.passes} passes)`, tokens(estimate.est_input_tokens)],
                [`Output tokens (×${estimate.passes} passes)`, tokens(estimate.est_output_tokens)],
                ['Estimated time', `~${Math.max(1, Math.ceil(estimate.est_minutes))} min`],
                ['Estimated cost', money(estimate.est_cost_usd), true],
              ]}
            />
            <div className="grid grid-cols-[auto_1fr] items-start gap-3 rounded-lg border border-warning/35 bg-warning-soft px-3 py-2.5">
              <ShieldAlert className="mt-0.5 size-4 text-warning" aria-hidden="true" />
              <p className="m-0 text-sm">
                {estimate.docs.toLocaleString()} images will be sent to Claude through your LiteLLM proxy. Nothing else leaves this Mac.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => start.mutate()} loading={start.isPending}>
                {start.isPending ? 'Starting…' : `Start auto-label · ${money(estimate.est_cost_usd)}`}
              </Button>
              <Button variant="ghost" onClick={() => setEstimate(null)}>
                Cancel
              </Button>
            </div>
          </>
        ) : (
          <Button variant="outline" className="justify-self-start" onClick={() => runEstimate.mutate()} loading={runEstimate.isPending}>
            {runEstimate.isPending ? 'Estimating…' : `Estimate ${dataset.unlabeled.toLocaleString()} rows`}
          </Button>
        )}
      </Step>
    )
  }

  const labelStep = stage3 ? (
    <Step state={status === 'done' ? 'done' : 'current'} n={3} title={<span className="flex items-center justify-between gap-2"><span>{status === 'paused' ? `Paused at ${done} of ${total}` : status === 'done' ? `Labelled ${done} of ${total}` : status === 'failed' ? `Stopped at ${done} of ${total}` : `Labelling ${done} of ${total}`}</span><span className="tabular-nums">{pct}%</span></span>}>
      <Progress size="lg" value={pct} tone={status === 'paused' ? 'paused' : status === 'done' ? 'success' : 'primary'} aria-label="Auto-label progress" />
      <Kv
        rows={[
          ['Cost so far', `${money(cost)}${estimate ? ` of ~${money(estimate.est_cost_usd)}` : ''}`],
          ['Flagged rows', String(live?.flagged ?? '—')],
          ['Skipped after 3 failures', String(skipped)],
        ]}
      />
      {status === 'running' || status === 'queued' || status === 'paused' ? (
        <div className="flex flex-wrap gap-2">
          {status === 'paused' ? (
            <Button size="sm" onClick={() => control.mutate('resume')} loading={control.isPending}>
              <Play className="size-[13px]" aria-hidden="true" />
              Resume
            </Button>
          ) : (
            <Button size="sm" variant="outline" onClick={() => control.mutate('pause')} loading={control.isPending}>
              <Pause className="size-[13px]" aria-hidden="true" />
              Pause
            </Button>
          )}
          <Button size="sm" variant="danger" onClick={() => control.mutate('cancel')}>
            Cancel job
          </Button>
        </div>
      ) : null}
      {job.data?.error ? <div role="alert" className="text-xs text-danger">{job.data.error}</div> : null}
      <div className="text-xs text-muted-foreground">Finished rows are never relabelled.{status === 'paused' ? ` Resuming continues from row ${done + 1}.` : ''}</div>
    </Step>
  ) : (
    <Step state="todo" n={3} title="Label">
      <div className="text-sm text-muted-foreground">Progress and cost stream here. You can pause and resume at any time.</div>
    </Step>
  )

  const chip = stage3 ? (
    <StatusChip status={status ?? 'queued'} />
  ) : (
    <span className="text-sm text-muted-foreground">
      {nothingLeft ? 'All rows have labels' : `${dataset.unlabeled.toLocaleString()} rows need labels`}
    </span>
  )

  return (
    <Card>
      <CardHeader>
        <CardTitle>Auto-label with Claude</CardTitle>
        {chip}
      </CardHeader>
      <div className="px-5 py-1 max-[700px]:px-3.5" aria-live="polite">
        {schemaStep}
        {estimateStep}
        {labelStep}
      </div>
    </Card>
  )
}
