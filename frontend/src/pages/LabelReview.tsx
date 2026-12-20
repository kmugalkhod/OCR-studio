/* eslint-disable react-refresh/only-export-components -- pages export a `route` object for discovery (lib/pages.ts) */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, Cpu, TriangleAlert } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'

import { PageHead } from '@/components/AppShell'
import { AutoLabelPanel } from '@/components/AutoLabelPanel'
import { EmptyState } from '@/components/EmptyState'
import { ErrorState } from '@/components/ErrorState'
import { FieldForm, applyEdits } from '@/components/FieldForm'
import { ImageViewer } from '@/components/ImageViewer'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ApiError, request } from '@/lib/api'
import type { PageRoute } from '@/lib/pages'
import { useDatasets } from '@/lib/system'

type Split = 'test' | 'val' | 'train'

/* Local shapes (backend/app/api/datasets.py and review.py). */
interface SplitStats {
  total: number
  labeled: number
  unlabeled: number
  invalid: number
  verified: number
}

interface DatasetDetail {
  id: string
  name: string
  total: number
  labeled: number
  unlabeled: number
  stats: Record<Split, SplitStats>
  schema: Record<string, unknown>
  fields: unknown[]
}

interface ReviewRow {
  id: string
  image: string
  image_url: string
  split: Split
  status: 'labeled' | 'unlabeled' | 'invalid'
  error: string | null
  fields: unknown
  source: 'human' | 'claude' | 'import' | null
  verified: boolean
  low_confidence: string[]
  claude_fields: unknown
  flagged: number
}

interface Queue {
  items: ReviewRow[]
  total: number
}

const SPLITS: { key: Split; label: string; strip: string }[] = [
  { key: 'test', label: 'Test', strip: 'Test · locked' },
  { key: 'val', label: 'Val', strip: 'Validation' },
  { key: 'train', label: 'Train', strip: 'Train' },
]

function pct(s: SplitStats | undefined): number {
  return s && s.total ? Math.round((s.verified / s.total) * 100) : 0
}

function Kbd({ children }: { children: string }) {
  return <span className="rounded-[4px] border border-b-2 border-border bg-card px-[5px] py-[3px] font-mono text-[11px] font-medium leading-none text-foreground">{children}</span>
}

function VerifiedStrip({ stats }: { stats: Record<Split, SplitStats> }) {
  return (
    <Card className="grid gap-3.5 p-5 max-[700px]:p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 font-display text-[1.0625rem] font-[650] tracking-[-0.012em] stretch-106">Verified</h3>
        <span className="text-sm text-muted-foreground">Training unlocks at 100% test</span>
      </div>
      {SPLITS.map(({ key, strip }) => {
        const s = stats[key]
        const p = pct(s)
        return (
          <div key={key} className="grid gap-1.5" data-testid={`verified-${key}`}>
            <div className="flex items-center justify-between">
              <span className="text-sm text-muted-foreground">{strip}</span>
              <span className="font-semibold tabular-nums">{p}%</span>
            </div>
            <Progress value={p} tone={p === 100 ? 'success' : 'primary'} aria-label={`${strip} ${p}% verified`} />
            <span className="text-xs text-muted-foreground tabular-nums">
              {s.verified.toLocaleString()} of {s.total.toLocaleString()}
            </span>
          </div>
        )
      })}
    </Card>
  )
}

function Reviewer({ dataset, split, onSplit }: { dataset: DatasetDetail; split: Split; onSplit: (s: Split) => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [index, setIndex] = useState(0)
  const [editing, setEditing] = useState(false)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const cardRef = useRef<HTMLDivElement>(null)

  const queue = useQuery({
    queryKey: ['review-queue', dataset.id, split],
    queryFn: ({ signal }) => request<Queue>('get', `/api/datasets/${dataset.id}/review-queue?split=${split}&limit=500`, { signal }),
  })
  const items = queue.data?.items ?? []
  const row = items[Math.min(index, Math.max(0, items.length - 1))]

  const resetRow = useCallback(() => {
    setEditing(false)
    setEdits({})
    setError(null)
  }, [])
  useEffect(() => {
    setIndex(0)
    resetRow()
  }, [split, dataset.id, resetRow])

  const move = useCallback(
    (dir: 1 | -1) => {
      if (!items.length) return
      setIndex((i) => Math.max(0, Math.min(items.length - 1, Math.min(i, items.length - 1) + dir)))
      resetRow()
    },
    [items.length, resetRow],
  )

  const accept = useMutation({
    mutationFn: (r: ReviewRow) => {
      const body = editing && Object.keys(edits).length ? { fields: applyEdits(r.fields, edits) } : { verified: true }
      return request<ReviewRow>('patch', `/api/datasets/${dataset.id}/rows/${r.id}`, { body })
    },
    onSuccess: (updated) => {
      queryClient.setQueryData<Queue>(['review-queue', dataset.id, split], (q) =>
        q ? { items: q.items.filter((it) => it.id !== updated.id), total: q.total - 1 } : q,
      )
      void queryClient.invalidateQueries({ queryKey: ['review-dataset', dataset.id] })
      void queryClient.invalidateQueries({ queryKey: ['datasets'] })
      toast.success(updated.source === 'human' ? 'Row saved and verified' : 'Row accepted', { description: updated.image })
      resetRow()
      cardRef.current?.focus()
    },
    onError: (err) => {
      const detail = err instanceof ApiError ? (err.detail as { detail?: { errors?: string[] } } | undefined)?.detail : undefined
      setError(detail?.errors?.length ? detail.errors.join('; ') : err.message)
      toast.error('Row not saved', { description: err.message })
    },
  })

  const startEdit = useCallback(() => {
    setEditing(true)
    window.setTimeout(() => formRef.current?.querySelector<HTMLInputElement>('input')?.focus(), 0)
  }, [])

  // Keyboard review: Enter accepts (or saves an edit), E edits, Esc leaves edit, ← → move between rows.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || !row) return
      const target = e.target as HTMLElement
      const inForm = formRef.current?.contains(target) ?? false
      const typing = target.closest('textarea, select, [role="combobox"], [role="listbox"], [role="dialog"], [contenteditable="true"]')
      const otherInput = target.tagName === 'INPUT' && !inForm
      if (typing || otherInput) return
      if (target.tagName === 'BUTTON' && (e.key === 'Enter' || e.key === ' ')) return
      if (e.key === 'Escape' && editing) {
        e.preventDefault()
        resetRow()
        cardRef.current?.focus()
      } else if (e.key === 'Enter' && !(inForm && target.tagName === 'INPUT' && editing)) {
        e.preventDefault()
        if (!accept.isPending) accept.mutate(row)
      } else if (editing) {
        return
      } else if (e.key === 'e' || e.key === 'E') {
        e.preventDefault()
        startEdit()
      } else if (e.key === 'ArrowRight') {
        e.preventDefault()
        move(1)
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
        move(-1)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [row, editing, accept, move, resetRow, startEdit])

  if (queue.isPending) {
    return (
      <Card aria-busy="true" aria-label="Loading rows" className="overflow-hidden">
        <div className="grid grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] max-[700px]:grid-cols-[minmax(0,1fr)]">
          <div className="grid min-h-[520px] place-items-center bg-muted max-[700px]:min-h-[300px]">
            <Skeleton className="h-[300px] w-[220px]" />
          </div>
          <div className="grid content-start gap-2 p-5">
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} className="h-[34px]" />
            ))}
          </div>
        </div>
      </Card>
    )
  }
  if (queue.isError) {
    return (
      <Card>
        <ErrorState title="Could not load the review queue" description={queue.error.message} onRetry={() => void queue.refetch()} details={queue.error.message} />
      </Card>
    )
  }
  if (!row) {
    const s = dataset.stats[split]
    const label = SPLITS.find((x) => x.key === split)!.strip.replace(' · locked', '')
    if (dataset.unlabeled > 0 && s.labeled === 0 && s.invalid === 0) {
      return (
        <Card>
          <EmptyState
            title={`${dataset.name} has no labels yet`}
            description={`${dataset.unlabeled.toLocaleString()} images, no labels. Suggest a schema from 5 sample images, then auto-label with Claude and review what it was unsure about.`}
          />
        </Card>
      )
    }
    const others = SPLITS.filter((x) => x.key !== split && pct(dataset.stats[x.key]) < 100)
    return (
      <Card>
        <EmptyState
          title={`Nothing left to review in ${label}`}
          description={
            split === 'test'
              ? `All ${s.total.toLocaleString()} test rows of ${dataset.name} are verified. Training and evaluation are now unlocked for this dataset.`
              : `Every ${label.toLowerCase()} row with fields is verified.`
          }
          actions={
            <>
              <Button onClick={() => navigate('/train')}>
                <Cpu className="size-[15px]" aria-hidden="true" />
                Go to Train
              </Button>
              {others[0] ? (
                <Button variant="outline" onClick={() => onSplit(others[0].key)}>
                  Review {others[0].strip.replace(' · locked', '')}
                </Button>
              ) : null}
            </>
          }
        />
      </Card>
    )
  }

  const position = Math.min(index, items.length - 1) + 1
  const sourceChip = row.source === 'claude' ? 'Claude · unverified' : row.source === 'human' ? 'Human · unverified' : 'Imported · unverified'
  return (
    <Card ref={cardRef} tabIndex={-1} className="overflow-hidden focus:outline-none" aria-label={`Review ${row.image}`}>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card-head px-5 py-3.5 max-[700px]:px-3.5 max-[700px]:py-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="truncate font-mono text-[12.5px]">{row.image}</span>
          {row.split === 'test' ? <StatusChip status="locked" /> : null}
          {row.low_confidence.length ? (
            <StatusChip tone="warning" icon={TriangleAlert} label={`${row.low_confidence.length} flagged field${row.low_confidence.length === 1 ? '' : 's'}`} />
          ) : null}
          {row.status === 'invalid' ? <StatusChip status="invalid" label="Invalid" /> : null}
          <StatusChip tone="neutral" label={sourceChip} icon={null} />
        </div>
        <div className="flex items-center gap-1">
          <span className="mr-1 text-sm text-muted-foreground tabular-nums">
            Row {position} of {items.length} · {items.length - 1} left
          </span>
          <Button variant="quiet" size="icon" aria-label="Previous row (Left arrow)" onClick={() => move(-1)} disabled={position === 1}>
            <ChevronLeft className="size-4" aria-hidden="true" />
          </Button>
          <Button variant="quiet" size="icon" aria-label="Next row (Right arrow)" onClick={() => move(1)} disabled={position === items.length}>
            <ChevronRight className="size-4" aria-hidden="true" />
          </Button>
        </div>
      </div>
      <div className="grid grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] max-[700px]:grid-cols-[minmax(0,1fr)]">
        <ImageViewer src={row.image_url} alt={`Document ${row.image}`} className="border-r border-border max-[700px]:border-b max-[700px]:border-r-0" />
        <FieldForm
          ref={formRef}
          name={row.image}
          fields={row.fields}
          claudeFields={row.source !== 'claude' && row.claude_fields ? row.claude_fields : undefined}
          lowConfidence={row.low_confidence}
          editing={editing}
          edits={edits}
          onEdit={(path, value) => setEdits((prev) => ({ ...prev, [path]: value }))}
          onAccept={() => !accept.isPending && accept.mutate(row)}
          onToggleEdit={() => (editing ? resetRow() : startEdit())}
          onNext={() => move(1)}
          onPrev={() => move(-1)}
          busy={accept.isPending}
          error={error ?? (row.status === 'invalid' && row.error ? `This row is invalid: ${row.error}. Edit the fields to fix it.` : null)}
        />
      </div>
      <div
        aria-label="Keyboard shortcuts"
        className="flex flex-wrap gap-3.5 border-t border-border bg-background px-5 py-2.5 text-xs text-muted-foreground max-[700px]:hidden"
      >
        <span className="inline-flex items-center gap-1.5">
          <Kbd>Enter</Kbd>Accept and next
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Kbd>E</Kbd>Edit fields
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Kbd>←</Kbd>
          <Kbd>→</Kbd>Previous / next
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Kbd>Esc</Kbd>Leave edit
        </span>
        <span className="ml-auto">Editing sets source to human</span>
      </div>
    </Card>
  )
}

function LabelReviewPage() {
  const datasets = useDatasets()
  const [datasetId, setDatasetId] = useState(() => localStorage.getItem('ocr-studio-review-dataset') ?? '')
  const [split, setSplit] = useState<Split>('test')

  useEffect(() => {
    const list = datasets.data ?? []
    if (list.length && !list.some((d) => d.id === datasetId)) setDatasetId(list[0].id)
  }, [datasets.data, datasetId])
  useEffect(() => {
    if (datasetId) localStorage.setItem('ocr-studio-review-dataset', datasetId)
  }, [datasetId])

  const dataset = useQuery({
    queryKey: ['review-dataset', datasetId],
    queryFn: ({ signal }) => request<DatasetDetail>('get', `/api/datasets/${datasetId}`, { signal }),
    enabled: Boolean(datasetId),
  })

  const picker = (
    <div className="flex flex-wrap items-center gap-2 max-[700px]:w-full">
      <Select value={datasetId} onValueChange={(v) => setDatasetId(v)} disabled={!datasets.data?.length}>
        <SelectTrigger className="w-[170px] min-w-0 max-[700px]:w-full [&>span]:truncate" aria-label="Dataset">
          <SelectValue placeholder="Pick a dataset" />
        </SelectTrigger>
        <SelectContent>
          {(datasets.data ?? []).map((d) => (
            <SelectItem key={d.id} value={d.id}>
              {d.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {dataset.data ? (
        <Tabs value={split} onValueChange={(v) => setSplit(v as Split)}>
          <TabsList variant="segmented" aria-label="Split">
            {SPLITS.map(({ key, label }) => (
              <TabsTrigger key={key} value={key}>
                {label} {pct(dataset.data.stats[key])}%
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
      ) : null}
    </div>
  )

  let body
  if (datasets.isPending || (datasetId && dataset.isPending)) {
    body = (
      <div aria-busy="true" aria-label="Loading" className="grid grid-cols-[minmax(0,1fr)_340px] gap-4 max-[1000px]:grid-cols-[minmax(0,1fr)]">
        <Skeleton className="h-[520px] rounded-lg" />
        <div className="grid content-start gap-4">
          <Skeleton className="h-[180px] rounded-lg" />
          <Skeleton className="h-[300px] rounded-lg" />
        </div>
      </div>
    )
  } else if (datasets.isError || dataset.isError) {
    const err = (datasets.error ?? dataset.error) as Error
    body = (
      <Card>
        <ErrorState
          title="Could not load Label Review"
          description={`${err.message} Check that python run.py is still running, then retry.`}
          onRetry={() => {
            void datasets.refetch()
            void dataset.refetch()
          }}
          details={err.message}
        />
      </Card>
    )
  } else if (!dataset.data) {
    body = (
      <Card>
        <EmptyState
          title="No datasets to review"
          description="Upload a zip of documents (with or without labels), or load the CORD sample, then come back to verify the labels."
          actions={
            <Button asChild>
              <Link to="/datasets">Go to Datasets</Link>
            </Button>
          }
        />
      </Card>
    )
  } else {
    const d = dataset.data
    body = (
      <div className="grid grid-cols-[minmax(0,1fr)_340px] gap-4 max-[1000px]:grid-cols-[minmax(0,1fr)]">
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start">
          <Reviewer dataset={d} split={split} onSplit={setSplit} />
        </div>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
          <VerifiedStrip stats={d.stats} />
          <AutoLabelPanel dataset={d} />
        </div>
      </div>
    )
  }

  return (
    <>
      <PageHead
        title="Label Review"
        description="Auto-label images with Claude, then verify every test row by hand. Low-confidence rows come first."
        actions={picker}
      />
      {body}
    </>
  )
}

export const route: PageRoute = { path: '/review', Component: LabelReviewPage }
