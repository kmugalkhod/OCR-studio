/** Shared queries for the shell: hardware/busy state, models, datasets and runs. */
import { useQuery } from '@tanstack/react-query'

import { request } from '@/lib/api'

export interface SystemInfo {
  chip: string
  memory_gb: number
  apple_silicon: boolean
  metal: boolean
  mock: boolean
  busy: 'idle' | 'training'
  training: { enabled: boolean; reason: string | null }
  baseline: { configured: boolean; available: boolean; model: string; reason: string | null }
}

export interface ModelInfo {
  id: string
  label: string
  kind: 'local' | 'api' | 'run'
  available: boolean
  reason: string | null
}

interface SplitStats {
  total: number
  labeled: number
  unlabeled: number
  invalid: number
  verified: number
}

export interface DatasetSummary {
  id: string
  name: string
  total: number
  stats: Record<'train' | 'val' | 'test', SplitStats>
}

export interface RunSummary {
  id: string
  status: string
  job_id: string | null
}

export interface JobInfo {
  id: string
  status: string
  progress: Record<string, unknown>
}

export function useSystem() {
  return useQuery({
    queryKey: ['system'],
    queryFn: ({ signal }) => request<SystemInfo>('get', '/api/system', { signal }),
    refetchInterval: 5000,
  })
}

export function useModels() {
  return useQuery({
    queryKey: ['models'],
    queryFn: ({ signal }) => request<ModelInfo[]>('get', '/api/models', { signal }),
  })
}

export function useDatasets() {
  return useQuery({
    queryKey: ['datasets'],
    queryFn: ({ signal }) => request<DatasetSummary[]>('get', '/api/datasets', { signal }),
  })
}

/** Rows that have fields but are not verified yet: the Label Review queue size. */
export function unverifiedCount(datasets: DatasetSummary[]): number {
  return datasets.reduce(
    (sum, d) =>
      sum +
      Object.values(d.stats ?? {}).reduce((n, s) => n + Math.max(0, s.labeled + s.invalid - s.verified), 0),
    0,
  )
}

/** The running training run and its job progress, polled while the machine is busy. */
export function useActiveRun(busy: boolean) {
  const runs = useQuery({
    queryKey: ['runs', 'active'],
    queryFn: ({ signal }) => request<RunSummary[]>('get', '/api/runs', { signal }),
    enabled: busy,
    refetchInterval: busy ? 5000 : false,
  })
  const run = runs.data?.find((r) => r.status === 'running') ?? null
  const job = useQuery({
    queryKey: ['jobs', run?.job_id],
    queryFn: ({ signal }) => request<JobInfo>('get', `/api/jobs/${run?.job_id}`, { signal }),
    enabled: busy && !!run?.job_id,
    refetchInterval: 3000,
  })
  return { run, job: job.data ?? null }
}

/** 0..1 progress from a job's progress dict (`progress`, or `done` / `total`), or null when unknown. */
export function progressFraction(progress: Record<string, unknown> | undefined): number | null {
  if (!progress) return null
  const p = progress.progress
  if (typeof p === 'number' && Number.isFinite(p)) return Math.min(1, Math.max(0, p > 1 ? p / 100 : p))
  const { done, total } = progress
  if (typeof done === 'number' && typeof total === 'number' && total > 0) return Math.min(1, done / total)
  return null
}

export function formatMemory(gb: number): string {
  return `${Number.isInteger(gb) ? gb : gb.toFixed(1)} GB`
}
