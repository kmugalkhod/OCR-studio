import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight } from 'lucide-react'

import { ErrorState } from '@/components/ErrorState'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { buildUrl, request } from '@/lib/api'
import { cn } from '@/lib/utils'

export interface DatasetRow {
  id: string
  image: string
  image_url: string
  split: 'train' | 'val' | 'test'
  status: 'labeled' | 'unlabeled' | 'invalid'
  error?: string | null
  verified: boolean
}

export interface RowsPage {
  items: DatasetRow[]
  total: number
  limit: number
  offset: number
}

type ThumbnailGridProps = {
  datasetId: string
  split?: 'train' | 'val' | 'test'
  status?: 'labeled' | 'unlabeled' | 'invalid'
  page: number
  onPageChange: (page: number) => void
  pageSize?: number
}

/** Paged grid of document thumbnails (lazy images, file name, invalid flag) for one split. */
export function ThumbnailGrid({ datasetId, split, status, page, onPageChange, pageSize = 12 }: ThumbnailGridProps) {
  const offset = page * pageSize
  const query = useQuery({
    queryKey: ['dataset-rows', datasetId, split, status, offset, pageSize],
    queryFn: ({ signal }) =>
      request<RowsPage>(
        'get',
        buildUrl('/api/datasets/{dataset_id}/rows', { dataset_id: datasetId }, { split, status, limit: pageSize, offset }),
        { signal },
      ),
    placeholderData: (previous) => previous,
  })

  if (query.isPending) {
    return (
      <div aria-busy="true" aria-label="Loading thumbnails" className="grid grid-cols-[repeat(auto-fill,minmax(104px,1fr))] gap-2.5">
        {Array.from({ length: pageSize }, (_, i) => (
          <Skeleton key={i} className="aspect-[.72]" />
        ))}
      </div>
    )
  }
  if (query.isError) {
    return (
      <ErrorState
        className="py-8"
        title="Could not load thumbnails"
        description={`${query.error.message} Retry, or reload the page.`}
        onRetry={() => void query.refetch()}
        retrying={query.isFetching}
        details={`GET /api/datasets/${datasetId}/rows: ${query.error.message}`}
      />
    )
  }

  const { items, total } = query.data
  if (items.length === 0) {
    return <p className="m-0 py-6 text-center text-sm text-muted-foreground">No rows match this filter.</p>
  }
  const first = offset + 1
  const last = offset + items.length
  return (
    <div className="grid gap-3.5">
      <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(104px,1fr))] gap-2.5 p-0">
        {items.map((row) => (
          <li key={row.id}>
            <figure
              className={cn(
                'm-0 grid gap-1.5 rounded-md border bg-muted px-2 pb-1.5 pt-2',
                row.status === 'invalid' ? 'border-danger/50' : 'border-border',
              )}
              title={row.error ?? undefined}
            >
              <img
                src={row.image_url}
                alt={`${row.image} (${row.split})`}
                loading="lazy"
                onError={(e) => {
                  e.currentTarget.style.visibility = 'hidden'
                }}
                className="block aspect-[.72] w-full rounded-[3px] bg-card object-cover object-top shadow-hair"
              />
              <figcaption className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
                <span className="truncate font-mono text-[10.5px]">{row.image}</span>
                {row.status === 'invalid' ? <StatusChip tone="danger" status="failed" label="invalid" /> : null}
              </figcaption>
            </figure>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm text-muted-foreground tabular-nums">
          Showing {first.toLocaleString()}–{last.toLocaleString()} of {total.toLocaleString()}
        </span>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => onPageChange(page - 1)}>
            <ChevronLeft className="size-3.5" aria-hidden="true" />
            Previous
          </Button>
          <Button variant="outline" size="sm" disabled={last >= total} onClick={() => onPageChange(page + 1)}>
            Next
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>
    </div>
  )
}
