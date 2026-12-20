/* eslint-disable react-refresh/only-export-components -- pages export a `route` object for discovery (lib/pages.ts) */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, Database, Loader2, Lock, TriangleAlert, Upload, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'

import { PageHead } from '@/components/AppShell'
import { EmptyState } from '@/components/EmptyState'
import { ErrorState } from '@/components/ErrorState'
import { StatusChip } from '@/components/StatusChip'
import type { RowsPage } from '@/components/ThumbnailGrid'
import { UploadDialog, type ImportReport, type UploadResult } from '@/components/UploadDialog'
import { ValidationReportTable } from '@/components/ValidationReportTable'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { request } from '@/lib/api'
import type { PageRoute } from '@/lib/pages'
import { cn } from '@/lib/utils'

export interface SplitStats {
  total: number
  labeled: number
  unlabeled: number
  invalid: number
  verified: number
  verified_pct: number
}

export interface DatasetSummary {
  id: string
  name: string
  source: string | null
  created_at: string
  hash: string | null
  total: number
  splits: Record<'train' | 'val' | 'test', number>
  labeled: number
  unlabeled: number
  invalid: number
  verified_pct: Record<'train' | 'val' | 'test', number>
  stats: Record<'train' | 'val' | 'test', SplitStats>
}

export interface DatasetDetail extends DatasetSummary {
  schema: Record<string, unknown>
  fields: { path: string; type: string; item_type?: string | null; group?: string | null }[]
  report: ImportReport
}

interface CordResult {
  dataset: DatasetSummary
  report: ImportReport
  created: boolean
}

/* Optional build-time cap for the CORD import (e.g. VITE_CORD_LIMIT=200 for a quick demo). */
const CORD_LIMIT = import.meta.env.VITE_CORD_LIMIT as string | undefined

function formatDate(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

function describe(d: DatasetSummary): string {
  if (d.source === 'cord') return 'CORD-v2 receipts · imported from dataset/cord-v2'
  if (d.labeled === 0 && d.unlabeled > 0) return `Images only · uploaded ${formatDate(d.created_at)}`
  return `Zip upload · ${formatDate(d.created_at)}`
}

function DatasetBadge({ d }: { d: DatasetSummary }) {
  if (d.invalid > 0) return <StatusChip tone="warning" icon={TriangleAlert} label={`${d.invalid} invalid row${d.invalid === 1 ? '' : 's'}`} />
  if (d.labeled === 0 && d.unlabeled > 0) return <StatusChip tone="info" label="Images only" icon={null} />
  return <StatusChip tone="success" status="done" label="Labelled" />
}

/* Split colours from the mockup: train = base series 55%, val = Claude series, test = foreground. */
const SPLIT_SWATCH = {
  train: 'bg-series-base/55',
  val: 'bg-series-claude',
  test: 'bg-foreground',
} as const

function SplitBar({ splits }: { splits: DatasetSummary['splits'] }) {
  const total = splits.train + splits.val + splits.test || 1
  return (
    <div className="grid gap-1.5">
      <div
        className="flex h-1.5 gap-0.5 overflow-hidden rounded-full"
        role="img"
        aria-label={`Splits: train ${splits.train}, validation ${splits.val}, test ${splits.test}`}
      >
        {(['train', 'val', 'test'] as const).map((s) =>
          splits[s] ? <i key={s} className={cn('block h-full', SPLIT_SWATCH[s])} style={{ width: `${(splits[s] / total) * 100}%` }} /> : null,
        )}
      </div>
      <div className="flex flex-wrap gap-3 text-xs text-muted-foreground tabular-nums">
        <span className="inline-flex items-center gap-[5px]">
          <i className={cn('inline-block size-2 rounded-[2px]', SPLIT_SWATCH.train)} />
          Train {splits.train.toLocaleString()}
        </span>
        <span className="inline-flex items-center gap-[5px]">
          <i className={cn('inline-block size-2 rounded-[2px]', SPLIT_SWATCH.val)} />
          Val {splits.val.toLocaleString()}
        </span>
        <span className="inline-flex items-center gap-[5px]">
          <i className={cn('inline-block size-2 rounded-[2px]', SPLIT_SWATCH.test)} />
          Test {splits.test.toLocaleString()}
          <Lock className="size-[11px]" aria-label="locked" />
        </span>
      </div>
    </div>
  )
}

/** One strip thumbnail; a missing or broken image becomes the dashed placeholder. */
function StripImage({ src }: { src?: string }) {
  const [broken, setBroken] = useState(false)
  if (!src || broken) return <div className="aspect-[.69] rounded-[3px] border border-dashed border-input" />
  return (
    <img
      src={src}
      alt=""
      loading="lazy"
      onError={() => setBroken(true)}
      className="block aspect-[.69] w-full rounded-[2px] bg-card object-cover object-top shadow-[0_2px_6px_-2px_hsl(var(--shadow-color)/.35)]"
    />
  )
}

function ThumbStrip({ datasetId }: { datasetId: string }) {
  const rows = useQuery({
    queryKey: ['dataset-rows', datasetId, 'strip'],
    queryFn: ({ signal }) => request<RowsPage>('get', `/api/datasets/${encodeURIComponent(datasetId)}/rows?limit=5`, { signal }),
  })
  const items = rows.data?.items ?? []
  return (
    <div
      aria-hidden="true"
      className="-mx-1.5 -mt-1.5 grid grid-cols-[repeat(5,minmax(0,1fr))] gap-1.5 rounded-[10px] border border-border/70 bg-[linear-gradient(135deg,hsl(var(--band))_0%,hsl(var(--muted))_100%)] p-2.5"
    >
      {Array.from({ length: 5 }, (_, i) => (
        <StripImage key={items[i]?.id ?? i} src={items[i]?.image_url} />
      ))}
    </div>
  )
}

function DatasetCard({ d }: { d: DatasetSummary }) {
  const detail = useQuery({
    queryKey: ['dataset', d.id],
    queryFn: ({ signal }) => request<DatasetDetail>('get', `/api/datasets/${encodeURIComponent(d.id)}`, { signal }),
  })
  const test = d.stats.test
  const pct = test.total ? Math.round((test.verified / test.total) * 100) : 0
  return (
    <Link
      to={`/datasets/${d.id}`}
      aria-label={`Dataset ${d.name}: ${d.total} documents, ${d.invalid} invalid, test ${pct}% verified`}
      className={cn(
        'grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3.5 rounded-lg border border-border/90 bg-card px-[18px] pb-4 pt-[18px] text-card-foreground no-underline shadow-card',
        'transition-[box-shadow,border-color,transform] hover:-translate-y-px hover:border-primary/45',
        'hover:shadow-[0_1px_2px_hsl(var(--shadow-color)/.06),0_14px_32px_-14px_hsl(var(--shadow-color)/.30)]',
        'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:hover:translate-y-0',
      )}
    >
      <ThumbStrip datasetId={d.id} />
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="m-0 truncate font-display text-[1.1875rem] font-[650] tracking-[-0.012em] stretch-110">{d.name}</h3>
          <div className="text-sm text-muted-foreground">{describe(d)}</div>
        </div>
        <div className="shrink-0">
          <DatasetBadge d={d} />
        </div>
      </div>
      <dl className="m-0 grid grid-cols-3 gap-2">
        {[
          ['Docs', d.total.toLocaleString()],
          ['Fields', detail.data ? String(detail.data.fields.length) : '—'],
          ['Invalid', d.invalid.toLocaleString()],
        ].map(([k, v]) => (
          <div key={k}>
            <dt className="text-xs font-medium text-muted-foreground">{k}</dt>
            <dd
              className={cn(
                'm-0 font-display text-2xl font-bold leading-[1.1] tracking-[-0.02em] tabular-nums stretch-106 max-[700px]:text-xl',
                k === 'Invalid' && d.invalid > 0 && 'text-danger',
              )}
            >
              {v}
            </dd>
          </div>
        ))}
      </dl>
      <SplitBar splits={d.splits} />
      <div className="flex items-center justify-between text-sm">
        <span className="text-muted-foreground">Test split verified</span>
        <span className="font-semibold tabular-nums">
          {test.verified.toLocaleString()} / {test.total.toLocaleString()}
          {pct < 100 && test.total ? ` · ${pct}%` : ''}
        </span>
      </div>
      <Progress value={pct} tone={pct === 100 ? 'success' : 'primary'} aria-label={`Test split ${pct}% verified`} />
    </Link>
  )
}

function ReportPanel({ result, onDismiss }: { result: UploadResult; onDismiss: () => void }) {
  const navigate = useNavigate()
  const { dataset, report } = result
  const n = report.invalid_count
  return (
    <Card className="mb-4" role="region" aria-label="Import report">
      <CardHeader>
        <div className="flex items-start gap-2.5">
          <CircleCheck className="mt-0.5 size-[18px] text-success" aria-hidden="true" />
          <div>
            <h3 className="m-0 font-display text-[1.0625rem] font-[650] tracking-[-0.012em] stretch-106">
              {dataset.name} imported{n ? ` with ${n} invalid row${n === 1 ? '' : 's'}` : ''}
            </h3>
            <div className="text-sm text-muted-foreground">
              {report.total.toLocaleString()} rows saved
              {n ? '. Invalid rows are kept and flagged, and excluded from training and evaluation.' : '. Every row passed validation.'}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => navigate(`/datasets/${dataset.id}`)}>
            Open dataset
          </Button>
          <Button variant="ghost" size="icon" className="size-7" aria-label="Dismiss report" onClick={onDismiss}>
            <X className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      </CardHeader>
      {n ? <ValidationReportTable invalid={report.invalid} /> : null}
    </Card>
  )
}

function DatasetsPage() {
  const queryClient = useQueryClient()
  const [uploadOpen, setUploadOpen] = useState(false)
  const [report, setReport] = useState<UploadResult | null>(null)
  const datasets = useQuery({
    queryKey: ['datasets'],
    queryFn: ({ signal }) => request<DatasetSummary[]>('get', '/api/datasets', { signal }),
  })

  const cord = useMutation({
    mutationFn: () =>
      request<CordResult>('post', `/api/datasets/sample/cord${CORD_LIMIT ? `?limit=${encodeURIComponent(CORD_LIMIT)}` : ''}`),
    onSuccess: (result) => {
      const s = result.dataset.splits
      const counts = `${result.dataset.name} · ${s.train.toLocaleString()} train / ${s.val.toLocaleString()} val / ${s.test.toLocaleString()} test`
      if (result.created) toast.success('CORD sample loaded', { description: counts })
      else toast.info('CORD sample is already loaded', { description: counts })
      void queryClient.invalidateQueries({ queryKey: ['datasets'] })
    },
    onError: (err) => toast.error('Could not load the CORD sample', { description: err.message }),
  })

  const actions = (
    <>
      <Button variant="outline" onClick={() => cord.mutate()} loading={cord.isPending}>
        {cord.isPending ? 'Loading CORD…' : (
          <>
            <Database className="size-[15px]" aria-hidden="true" />
            Load CORD sample
          </>
        )}
      </Button>
      <Button onClick={() => setUploadOpen(true)}>
        <Upload className="size-[15px]" aria-hidden="true" />
        Upload zip
      </Button>
    </>
  )

  const onImported = (result: UploadResult) => {
    setReport(result)
    void queryClient.invalidateQueries({ queryKey: ['datasets'] })
  }

  let body
  if (datasets.isPending) {
    body = (
      <div aria-busy="true" aria-label="Loading datasets" className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-4">
        {[0, 1, 2].map((i) => (
          <Card key={i} className="grid gap-3.5 p-[18px]">
            <Skeleton className="h-[18px] w-1/2" />
            <Skeleton className="h-3 w-4/5" />
            <div className="grid grid-cols-3 gap-2">
              <Skeleton className="h-[34px]" />
              <Skeleton className="h-[34px]" />
              <Skeleton className="h-[34px]" />
            </div>
            <Skeleton className="h-1.5" />
            <Skeleton className="h-3 w-3/5" />
          </Card>
        ))}
      </div>
    )
  } else if (datasets.isError) {
    body = (
      <Card>
        <ErrorState
          title="Could not load datasets"
          description={`${datasets.error.message} Check that python run.py is still running in your terminal, then retry.`}
          onRetry={() => void datasets.refetch()}
          retrying={datasets.isFetching}
          details={`GET /api/datasets: ${datasets.error.message}`}
        />
      </Card>
    )
  } else if (datasets.data.length === 0 && !cord.isPending) {
    body = (
      <Card>
        <EmptyState
          title="No datasets yet"
          description="Start with the CORD-v2 receipts already on this Mac (800 train, 100 validation, 100 test), or upload a zip of your own documents."
          actions={
            <>
              <Button onClick={() => cord.mutate()}>
                <Database className="size-[15px]" aria-hidden="true" />
                Load CORD sample
              </Button>
              <Button variant="outline" onClick={() => setUploadOpen(true)}>
                <Upload className="size-[15px]" aria-hidden="true" />
                Upload zip
              </Button>
            </>
          }
          hint="Reads dataset/cord-v2/data/*.parquet · downloads from Hugging Face only if that folder is missing"
        />
      </Card>
    )
  } else {
    body = (
      <div className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-4 max-[700px]:grid-cols-1">
        {cord.isPending ? (
          <Card className="grid content-start gap-3 p-[18px]" role="status" aria-label="Loading the CORD sample">
            <div className="flex items-center gap-2">
              <Loader2 className="size-4 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
              <h3 className="m-0 font-display text-[1.0625rem] font-[650] stretch-106">Loading CORD sample</h3>
            </div>
            <p className="m-0 text-sm text-muted-foreground">
              Reading the parquet files, writing images and keeping the official train / validation / test splits.
            </p>
            <Progress value={null} aria-label="CORD import progress" />
          </Card>
        ) : null}
        {datasets.data.map((d) => (
          <DatasetCard key={d.id} d={d} />
        ))}
      </div>
    )
  }

  return (
    <>
      <PageHead
        title="Datasets"
        description="Document sets with their schema, splits and validation report. The test split is locked at creation and never used for training."
        actions={actions}
      />
      {report ? <ReportPanel result={report} onDismiss={() => setReport(null)} /> : null}
      {body}
      <UploadDialog open={uploadOpen} onOpenChange={setUploadOpen} onImported={onImported} />
    </>
  )
}

export const route: PageRoute = { path: '/datasets', Component: DatasetsPage }
