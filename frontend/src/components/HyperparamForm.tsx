import { Lock, Play } from 'lucide-react'
import { useEffect, useId, useState, type ReactNode } from 'react'

import type { Tier } from '@/components/TierCard'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { Hyperparams } from '@/lib/runs'
import type { ModelInfo } from '@/lib/system'

type Key = keyof Hyperparams

/* Same bounds as the server (RunCreate.hyperparams), so a value the form accepts is never a 422. */
const FIELDS: { key: Key; label: string; min: number; max: number; int: boolean; minExclusive?: boolean; hint?: string }[] = [
  { key: 'epochs', label: 'Epochs', min: 1, max: 50, int: true },
  { key: 'lr', label: 'Learning rate', min: 0, max: 1, int: false, minExclusive: true },
  { key: 'lora_r', label: 'LoRA r', min: 1, max: 256, int: true },
  { key: 'lora_alpha', label: 'LoRA alpha', min: 0, max: 1024, int: false, minExclusive: true },
  { key: 'batch_size', label: 'Batch size', min: 1, max: 64, int: true },
  { key: 'grad_accum', label: 'Grad accum', min: 1, max: 256, int: true },
  { key: 'max_pixels', label: 'max_pixels', min: 784, max: 4_000_000, int: true, hint: 'Lower if you hit OOM' },
]

function show(key: Key, value: number): string {
  if (key === 'lr') return value.toExponential().replace(/\.?0+e/, 'e') // 0.0001 -> "1e-4"
  if (key === 'max_pixels') return value.toLocaleString('en-US')
  return String(value)
}

function parse(field: (typeof FIELDS)[number], text: string): { value?: number; error?: string } {
  const cleaned = text.replace(/[,\s_]/g, '')
  if (!cleaned) return { error: 'Required' }
  const value = Number(cleaned)
  if (!Number.isFinite(value)) return { error: 'Enter a number' }
  if (field.int && !Number.isInteger(value)) return { error: 'Whole number' }
  const low = field.minExclusive ? value <= field.min : value < field.min
  if (low || value > field.max) {
    return { error: `${field.minExclusive ? `More than ${field.min}` : `From ${field.min.toLocaleString('en-US')}`} to ${field.max.toLocaleString('en-US')}` }
  }
  return { value }
}

export interface StartRequest {
  dataset_id: string
  base_model: string
  hyperparams: Hyperparams
}

type HyperparamFormProps = {
  tier: Tier
  datasets: { id: string; name: string }[]
  datasetId: string | null
  onDatasetChange: (id: string) => void
  models: ModelInfo[]
  /** Why Start is disabled, shown as a banner linked to the button (aria-describedby). */
  block: { title: string; body: ReactNode; action?: ReactNode } | null
  onStart: (request: StartRequest) => void
  starting: boolean
}

/** "New run": dataset, base model and the tier's hyperparameters, all editable. */
export function HyperparamForm({
  tier,
  datasets,
  datasetId,
  onDatasetChange,
  models,
  block,
  onStart,
  starting,
}: HyperparamFormProps) {
  const id = useId()
  const locals = models.filter((m) => m.kind === 'local')
  const [baseModel, setBaseModel] = useState(tier.base_model)
  const [values, setValues] = useState<Record<Key, string>>(() =>
    Object.fromEntries(FIELDS.map((f) => [f.key, show(f.key, tier[f.key])])) as Record<Key, string>,
  )
  // A different tier (e.g. after the hardware probe) resets the defaults.
  const tierKey = JSON.stringify(tier)
  useEffect(() => {
    const t = JSON.parse(tierKey) as Tier
    setBaseModel(t.base_model)
    setValues(Object.fromEntries(FIELDS.map((f) => [f.key, show(f.key, t[f.key])])) as Record<Key, string>)
  }, [tierKey])

  const parsed = FIELDS.map((f) => ({ field: f, ...parse(f, values[f.key]) }))
  const invalid = parsed.some((p) => p.error)
  const blockId = `${id}-block`

  const submit = () => {
    if (!datasetId || invalid || block) return
    const hyperparams = Object.fromEntries(parsed.map((p) => [p.field.key, p.value])) as unknown as Hyperparams
    onStart({ dataset_id: datasetId, base_model: baseModel, hyperparams })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>New run</CardTitle>
        <CardDescription>Tier defaults · edit any value</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3.5">
        <form
          className="contents"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
          aria-label="New training run"
        >
          <div className="grid grid-cols-2 gap-3 max-[700px]:grid-cols-1">
            <div className="grid min-w-0 gap-1.5">
              <Label htmlFor={`${id}-ds`}>Dataset</Label>
              <Select value={datasetId ?? undefined} onValueChange={onDatasetChange}>
                <SelectTrigger id={`${id}-ds`}>
                  <SelectValue placeholder="No datasets yet" />
                </SelectTrigger>
                <SelectContent>
                  {datasets.map((d) => (
                    <SelectItem key={d.id} value={d.id}>
                      {d.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="grid min-w-0 gap-1.5">
              <Label htmlFor={`${id}-bm`}>Base model</Label>
              <Select value={baseModel} onValueChange={setBaseModel}>
                <SelectTrigger id={`${id}-bm`}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(locals.length ? locals : [{ id: tier.base_model, label: tier.base_model } as ModelInfo]).map((m) => (
                    <SelectItem key={m.id} value={m.id}>
                      {m.id}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="grid grid-cols-[repeat(auto-fill,minmax(120px,1fr))] gap-3">
            {parsed.map(({ field, error }) => {
              const inputId = `${id}-${field.key}`
              return (
                <div key={field.key} className="grid min-w-0 content-start gap-1.5">
                  <Label htmlFor={inputId}>{field.label}</Label>
                  <Input
                    id={inputId}
                    className="tabular"
                    inputMode="decimal"
                    value={values[field.key]}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error || field.hint ? `${inputId}-hint` : undefined}
                    onChange={(e) => setValues((v) => ({ ...v, [field.key]: e.target.value }))}
                  />
                  {(error || field.hint) && (
                    <span id={`${inputId}-hint`} className={error ? 'text-xs text-danger' : 'text-xs text-muted-foreground'}>
                      {error ?? field.hint}
                    </span>
                  )}
                </div>
              )
            })}
          </div>

          {block && (
            <div
              id={blockId}
              className="grid grid-cols-[auto_1fr] items-start gap-x-3 gap-y-2 rounded-lg border border-warning/35 bg-warning-soft px-3 py-2.5"
              data-testid="start-blocked"
            >
              <Lock className="mt-0.5 size-4 text-warning" aria-hidden="true" />
              <div>
                <h4 className="m-0 mb-0.5 font-sans text-base font-semibold">{block.title}</h4>
                <p className="m-0 text-sm">{block.body}</p>
              </div>
              {block.action && <div className="col-start-2">{block.action}</div>}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="submit"
              disabled={Boolean(block) || invalid || !datasetId}
              aria-describedby={block ? blockId : undefined}
              loading={starting}
            >
              {!starting && <Play className="size-[13px]" aria-hidden="true" />}
              {starting ? 'Starting' : 'Start training'}
            </Button>
            {!block && (
              <span className="text-xs text-muted-foreground">
                {invalid ? 'Fix the highlighted values to start.' : 'Runs one at a time; a second run waits in the queue.'}
              </span>
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
