/* eslint-disable react-refresh/only-export-components -- pages export a `route` object for discovery (lib/pages.ts) */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, Lock, Pencil, Trash2 } from 'lucide-react'
import { useCallback, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'

import { PageHead } from '@/components/AppShell'
import { ErrorState } from '@/components/ErrorState'
import { JsonEditor, type SchemaCheck } from '@/components/JsonEditor'
import { JsonViewer } from '@/components/JsonViewer'
import { StatusChip } from '@/components/StatusChip'
import { ThumbnailGrid } from '@/components/ThumbnailGrid'
import { SplitStatsTable, ValidationReportTable } from '@/components/ValidationReportTable'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { request } from '@/lib/api'
import type { PageRoute } from '@/lib/pages'
import type { DatasetDetail } from '@/pages/Datasets'

type Split = 'train' | 'val' | 'test'
type Filter = 'all' | 'invalid' | 'labeled' | 'unlabeled'

function SchemaPanel({ dataset, editing, onEditingChange }: { dataset: DatasetDetail; editing: boolean; onEditingChange: (v: boolean) => void }) {
  const queryClient = useQueryClient()
  const pretty = JSON.stringify(dataset.schema, null, 2)
  const [text, setText] = useState(pretty)
  const [check, setCheck] = useState<SchemaCheck>({ state: 'empty' })
  const onCheck = useCallback((c: SchemaCheck) => setCheck(c), [])
  const save = useMutation({
    mutationFn: (schema: Record<string, unknown>) =>
      request<DatasetDetail>('put', `/api/datasets/${encodeURIComponent(dataset.id)}/schema`, { body: { schema } }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['dataset', dataset.id], updated)
      void queryClient.invalidateQueries({ queryKey: ['datasets'] })
      void queryClient.invalidateQueries({ queryKey: ['dataset-rows', dataset.id] })
      toast.success('Schema saved', {
        description: `${updated.total.toLocaleString()} rows re-validated · ${updated.invalid} invalid`,
      })
      onEditingChange(false)
    },
    onError: (err) => toast.error('Schema not saved', { description: err.message }),
  })
  const fieldCount = dataset.fields.length
  const errorCount = check.state === 'invalid' ? 1 : 0

  if (!editing) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Schema</CardTitle>
          {fieldCount ? <StatusChip status="done" tone="success" label="Valid" /> : <StatusChip tone="neutral" label="No schema" icon={null} />}
        </CardHeader>
        <CardContent>
          <JsonViewer value={dataset.schema} label="Schema template" className="[&_pre]:text-xs" />
        </CardContent>
      </Card>
    )
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Schema</CardTitle>
        {errorCount ? <StatusChip status="failed" label="1 error" /> : <StatusChip status="done" tone="success" label="Valid" />}
      </CardHeader>
      <CardContent className="grid gap-2">
        <JsonEditor label="Template (JSON)" helper="" value={text} onChange={setText} onCheck={onCheck} minHeight="200px" />
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            size="sm"
            disabled={save.isPending}
            onClick={() => {
              setText(pretty)
              onEditingChange(false)
            }}
          >
            Discard
          </Button>
          <Button
            size="sm"
            disabled={check.state !== 'valid'}
            loading={save.isPending}
            onClick={() => check.state === 'valid' && save.mutate(check.template)}
          >
            {save.isPending ? 'Saving…' : `Save and re-validate ${dataset.total.toLocaleString()} rows`}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function DeleteDialog({ dataset, open, onOpenChange }: { dataset: DatasetDetail; open: boolean; onOpenChange: (v: boolean) => void }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => request('delete', `/api/datasets/${encodeURIComponent(dataset.id)}`),
    onSuccess: () => {
      toast.success('Dataset deleted', { description: `${dataset.name} · ${dataset.total.toLocaleString()} rows` })
      void queryClient.invalidateQueries({ queryKey: ['datasets'] })
      navigate('/datasets')
    },
    onError: (err) => toast.error('Could not delete the dataset', { description: err.message }),
  })
  return (
    <Dialog open={open} onOpenChange={(v) => !remove.isPending && onOpenChange(v)}>
      <DialogContent className="max-w-[440px]">
        <DialogHeader>
          <DialogTitle>Delete {dataset.name}?</DialogTitle>
          <DialogDescription>
            This removes its {dataset.total.toLocaleString()} rows and images from this Mac. Runs and evaluations that used it keep
            their records.
          </DialogDescription>
        </DialogHeader>
        <DialogBody />
        <DialogFooter>
          <Button variant="ghost" disabled={remove.isPending} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate()}>
            {remove.isPending ? 'Deleting…' : 'Delete dataset'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function DatasetDetailPage() {
  const { id = '' } = useParams()
  const [chosenSplit, setSplit] = useState<Split | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [page, setPage] = useState(0)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const dataset = useQuery({
    queryKey: ['dataset', id],
    queryFn: ({ signal }) => request<DatasetDetail>('get', `/api/datasets/${encodeURIComponent(id)}`, { signal }),
  })

  const crumb = (
    <>
      <Link to="/datasets" className="text-muted-foreground no-underline hover:text-foreground">
        Datasets
      </Link>
      <ChevronRight className="size-3" aria-hidden="true" />
      <span className="text-foreground">{dataset.data?.name ?? id}</span>
    </>
  )

  if (dataset.isPending) {
    return (
      <>
        <PageHead title={<Skeleton className="h-9 w-48" />} crumb={crumb} />
        <div aria-busy="true" aria-label="Loading dataset" className="grid grid-cols-[minmax(0,1fr)_340px] gap-4 max-[1000px]:grid-cols-[minmax(0,1fr)]">
          <Card className="p-5">
            <div className="grid grid-cols-[repeat(auto-fill,minmax(104px,1fr))] gap-2.5">
              {Array.from({ length: 12 }, (_, i) => (
                <Skeleton key={i} className="aspect-[.72]" />
              ))}
            </div>
          </Card>
          <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
            <Skeleton className="h-40 rounded-lg" />
            <Skeleton className="h-[220px] rounded-lg" />
          </div>
        </div>
      </>
    )
  }
  if (dataset.isError) {
    const notFound = dataset.error.message === 'Dataset not found'
    return (
      <>
        <PageHead title={notFound ? 'Dataset not found' : id} crumb={crumb} />
        <Card>
          <ErrorState
            title={notFound ? 'This dataset does not exist' : `Could not load ${id}`}
            description={
              notFound
                ? 'It may have been deleted. Go back to Datasets and pick another one.'
                : `GET /api/datasets/${id} failed: ${dataset.error.message} Retry, or check the terminal running python run.py.`
            }
            onRetry={notFound ? undefined : () => void dataset.refetch()}
            retrying={dataset.isFetching}
            details={`GET /api/datasets/${id}: ${dataset.error.message}`}
          />
        </Card>
      </>
    )
  }

  const d = dataset.data
  const source = d.source === 'cord' ? 'CORD-v2 receipts' : d.labeled === 0 && d.unlabeled > 0 ? 'Images only' : 'Zip upload'
  const created = new Date(d.created_at)
  const when = Number.isNaN(created.getTime())
    ? d.created_at
    : created.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
  const hash = d.hash ? ` · hash ${d.hash.slice(0, 4)}…${d.hash.slice(-4)}` : ''
  const statusFilter = filter === 'all' ? undefined : filter
  // Open on the first split that has rows (an images-only import is all test), until the user picks one.
  const split: Split = chosenSplit ?? (['train', 'val', 'test'] as const).find((s) => d.splits[s] > 0) ?? 'train'

  return (
    <>
      <PageHead
        title={d.name}
        crumb={crumb}
        description={`${source} · imported ${when}${hash}`}
        actions={
          <>
            <Button variant="outline" onClick={() => setEditing(true)} disabled={editing}>
              <Pencil className="size-[15px]" aria-hidden="true" />
              Edit schema
            </Button>
            <Button variant="danger" onClick={() => setDeleting(true)}>
              <Trash2 className="size-[15px]" aria-hidden="true" />
              Delete
            </Button>
          </>
        }
      />
      <div className="grid grid-cols-[minmax(0,1fr)_340px] gap-4 max-[1000px]:grid-cols-[minmax(0,1fr)]">
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
          <Card>
            <CardHeader>
              <Tabs
                value={split}
                onValueChange={(v) => {
                  setSplit(v as Split)
                  setPage(0)
                }}
              >
                <TabsList variant="segmented" aria-label="Split">
                  <TabsTrigger value="train">Train {d.splits.train.toLocaleString()}</TabsTrigger>
                  <TabsTrigger value="val">Val {d.splits.val.toLocaleString()}</TabsTrigger>
                  <TabsTrigger value="test">Test {d.splits.test.toLocaleString()}</TabsTrigger>
                </TabsList>
              </Tabs>
              <Select
                value={filter}
                onValueChange={(v) => {
                  setFilter(v as Filter)
                  setPage(0)
                }}
              >
                <SelectTrigger className="w-[150px]" aria-label="Filter rows">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All rows</SelectItem>
                  <SelectItem value="invalid">Invalid only</SelectItem>
                  <SelectItem value="labeled">Labelled</SelectItem>
                  <SelectItem value="unlabeled">Unlabelled</SelectItem>
                </SelectContent>
              </Select>
            </CardHeader>
            <CardContent>
              <ThumbnailGrid datasetId={d.id} split={split} status={statusFilter} page={page} onPageChange={setPage} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Validation report</CardTitle>
              <span className="text-sm text-muted-foreground tabular-nums">
                {d.invalid.toLocaleString()} invalid of {d.total.toLocaleString()}
              </span>
            </CardHeader>
            <SplitStatsTable stats={d.stats} />
            {d.report.invalid_count > 0 ? (
              <div className="border-t border-border">
                <h4 className="m-0 px-4 pb-1 pt-3.5 text-sm font-semibold">Invalid rows</h4>
                <ValidationReportTable invalid={d.report.invalid} />
              </div>
            ) : null}
          </Card>
        </div>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
          <Card className="grid gap-3 p-5">
            <h3 className="m-0 font-display text-[1.0625rem] font-[650] tracking-[-0.012em] stretch-106">Splits</h3>
            <dl className="m-0 grid grid-cols-[1fr_auto] gap-x-4 gap-y-2 text-sm">
              {[
                ['Train', d.splits.train.toLocaleString()],
                ['Validation', d.splits.val.toLocaleString()],
                ['Test (locked)', d.splits.test.toLocaleString()],
                ['Leaf fields', String(d.fields.length)],
                ['Source', d.source === 'cord' ? 'Imported labels' : d.labeled ? 'labels.jsonl' : 'Images only'],
              ].map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-muted-foreground">{k}</dt>
                  <dd className="m-0 text-right font-medium tabular-nums">{v}</dd>
                </div>
              ))}
            </dl>
            <div className="grid grid-cols-[auto_1fr] items-start gap-3 rounded-lg border border-info/30 bg-info-soft px-3 py-2.5">
              <Lock className="mt-0.5 size-4 text-info" aria-hidden="true" />
              <p className="m-0 text-sm">The test split was fixed at import. No action can move rows into or out of it.</p>
            </div>
          </Card>
          <SchemaPanel key={editing ? 'edit' : 'view'} dataset={d} editing={editing} onEditingChange={setEditing} />
        </div>
      </div>
      <DeleteDialog dataset={d} open={deleting} onOpenChange={setDeleting} />
    </>
  )
}

export const route: PageRoute = { path: '/datasets/:id', Component: DatasetDetailPage }
