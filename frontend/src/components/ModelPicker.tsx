import { Check } from 'lucide-react'
import { useId } from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { useModels, type ModelInfo } from '@/lib/system'

/** Fixed chart series: base = slate, Claude = amber, trained run = cobalt (design-notes → Tokens). */
const SERIES: Record<ModelInfo['kind'], string> = {
  local: 'bg-series-base',
  api: 'bg-series-claude',
  run: 'bg-series-trained',
}

export interface ModelPickerProps {
  /** Group label read by screen readers (and shown when `showLabel`). */
  label: string
  showLabel?: boolean
  /** `single` behaves as a radio group; `multi` as checkboxes (Compare, Evaluate). */
  mode: 'single' | 'multi'
  value: string[]
  onChange: (ids: string[]) => void
  /** Most models selectable in `multi` mode. */
  max?: number
  /** Limit the list, e.g. to local models only. */
  filter?: (model: ModelInfo) => boolean
}

/** Toggle buttons over GET /api/models. Unavailable models are dashed, aria-disabled, and say why in text. */
export function ModelPicker({ label, showLabel = false, mode, value, onChange, max = 3, filter }: ModelPickerProps) {
  const id = useId()
  const { data, isPending, isError, refetch } = useModels()
  const models = (data ?? []).filter((m) => (filter ? filter(m) : true))
  const atMax = mode === 'multi' && value.length >= max

  const labelEl = (
    <span id={`${id}-label`} className={cn('text-sm font-medium', !showLabel && 'sr-only')}>
      {label}
    </span>
  )

  if (isPending) {
    return (
      <div className="grid gap-1.5" aria-busy="true">
        {labelEl}
        <div className="flex flex-wrap gap-2">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-[34px] w-32 animate-pulse rounded-md bg-muted" />
          ))}
        </div>
      </div>
    )
  }
  if (isError) {
    return (
      <div className="grid gap-1.5" role="alert">
        {labelEl}
        <div className="flex flex-wrap items-center gap-2 text-sm text-danger">
          Could not load the model list.
          <Button variant="outline" size="sm" onClick={() => refetch()}>
            Retry
          </Button>
        </div>
      </div>
    )
  }

  const toggle = (model: ModelInfo) => {
    const selected = value.includes(model.id)
    if (mode === 'single') return onChange([model.id])
    if (selected) return onChange(value.filter((v) => v !== model.id))
    if (!atMax) onChange([...value, model.id])
  }

  const reasons = models
    .map((m) => {
      const selected = value.includes(m.id)
      if (!m.available) return { model: m, reason: m.reason ?? 'Not available on this machine' }
      if (atMax && !selected) return { model: m, reason: `Up to ${max} models can be compared` }
      return null
    })
    .filter((r): r is { model: ModelInfo; reason: string } => r !== null)
  const reasonOf = new Map(reasons.map((r) => [r.model.id, r.reason]))

  return (
    <div className="grid gap-1.5">
      {labelEl}
      <div
        className="flex flex-wrap gap-2"
        role={mode === 'single' ? 'radiogroup' : 'group'}
        aria-labelledby={`${id}-label`}
        data-testid="model-picker"
      >
        {models.map((model) => {
          const selected = value.includes(model.id)
          const reason = reasonOf.get(model.id)
          const disabled = reason !== undefined
          return (
            <button
              key={model.id}
              type="button"
              role={mode === 'single' ? 'radio' : 'checkbox'}
              aria-checked={selected}
              aria-disabled={disabled || undefined}
              aria-describedby={disabled ? `${id}-why-${model.id}` : undefined}
              onClick={() => !disabled && toggle(model)}
              className={cn(
                'inline-flex h-[34px] items-center gap-2 rounded-md border border-input bg-card px-3 font-sans text-sm font-medium text-foreground transition-colors ease-out hover:bg-muted',
                selected && 'border-primary bg-accent text-accent-foreground hover:bg-accent',
                disabled && 'cursor-not-allowed border-dashed opacity-[0.62] hover:bg-card',
              )}
            >
              {mode === 'multi' && (
                <span
                  className={cn(
                    'grid size-3.5 place-items-center rounded-[4px] border-[1.5px] border-input',
                    selected && 'border-primary bg-primary text-primary-foreground',
                  )}
                  aria-hidden="true"
                >
                  {selected && <Check className="size-2.5" strokeWidth={3} />}
                </span>
              )}
              <span className={cn('inline-block size-2 rounded-[2px]', SERIES[model.kind])} aria-hidden="true" />
              {model.label}
            </button>
          )
        })}
      </div>
      {reasons.length > 0 && (
        <ul className="m-0 grid list-none gap-0.5 p-0 text-xs text-muted-foreground">
          {reasons.map(({ model, reason }) => (
            <li key={model.id} id={`${id}-why-${model.id}`}>
              <span className="font-medium text-foreground">{model.label}:</span> {reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
