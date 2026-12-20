import { Square } from 'lucide-react'

import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDuration, formatStarted, isActive, splitError, type Run } from '@/lib/runs'
import { cn } from '@/lib/utils'

type RunsTableProps = {
  runs: Run[]
  datasetNames: Map<string, string>
  selectedId: string | null
  onSelect: (id: string) => void
  onCancel: (run: Run) => void
  cancelling: string | null
}

/** Every run, newest first, with a written status chip, the failure reason, best val loss and duration. */
export function RunsTable({ runs, datasetNames, selectedId, onSelect, onCancel, cancelling }: RunsTableProps) {
  const running = runs.find((r) => r.status === 'running')
  return (
    <Card>
      <CardHeader>
        <CardTitle>Runs</CardTitle>
        <CardDescription>Saved under data/runs/</CardDescription>
      </CardHeader>
      <Table data-testid="runs-table" className="[&_tr>*:first-child]:max-[700px]:sticky [&_tr>*:first-child]:max-[700px]:left-0 [&_tr>*:first-child]:max-[700px]:z-[1] [&_tr>*:first-child]:max-[700px]:bg-card">
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Dataset</TableHead>
            <TableHead numeric>Epochs</TableHead>
            <TableHead numeric>Best val loss</TableHead>
            <TableHead numeric>Duration</TableHead>
            <TableHead>Started</TableHead>
            <TableHead>
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.map((run) => {
            const failure = run.status === 'failed' ? splitError(run.error) : null
            const best = run.metrics?.best_val_loss
            const started =
              run.status === 'queued'
                ? running
                  ? `Waiting for ${running.id}`
                  : run.queue_position
                    ? `Queue position ${run.queue_position}`
                    : 'Waiting to start'
                : formatStarted(run.created_at)
            return (
              <TableRow key={run.id} data-state={run.id === selectedId ? 'selected' : undefined} data-run-id={run.id}>
                <TableCell className="whitespace-nowrap">
                  <button
                    type="button"
                    onClick={() => onSelect(run.id)}
                    aria-pressed={run.id === selectedId}
                    aria-label={`Show run ${run.id}`}
                    className={cn(
                      'rounded-sm font-mono text-[0.8125rem] underline-offset-2 hover:underline',
                      run.id === selectedId && 'font-semibold text-accent-foreground',
                    )}
                  >
                    {run.id}
                  </button>
                </TableCell>
                <TableCell>
                  <StatusChip status={run.status} />
                  {failure && (
                    <div className="mt-[3px] max-w-[42ch] text-xs text-muted-foreground">
                      {failure.message}
                      {failure.hint ? `: ${failure.hint}` : ''}
                    </div>
                  )}
                </TableCell>
                <TableCell className="whitespace-nowrap">{datasetNames.get(run.dataset_id) ?? run.dataset_id}</TableCell>
                <TableCell numeric>{run.config.hyperparams?.epochs ?? '—'}</TableCell>
                <TableCell numeric>{typeof best === 'number' ? best.toFixed(3) : '—'}</TableCell>
                <TableCell numeric>{isActive(run) ? '—' : formatDuration(run.metrics?.duration_s)}</TableCell>
                <TableCell className="whitespace-nowrap">{started}</TableCell>
                <TableCell className="text-right">
                  {isActive(run) && (
                    <Button
                      variant="danger"
                      size="sm"
                      onClick={() => onCancel(run)}
                      loading={cancelling === run.id}
                      aria-label={`Cancel run ${run.id}`}
                    >
                      {cancelling !== run.id && <Square className="size-[13px]" aria-hidden="true" />}
                      {cancelling === run.id ? 'Cancelling' : 'Cancel'}
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    </Card>
  )
}
