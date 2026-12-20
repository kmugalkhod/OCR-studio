import { StatusChip } from '@/components/StatusChip'
import { Card, CardContent, CardTitle } from '@/components/ui/card'
import type { ModelInfo, SystemInfo } from '@/lib/system'
import { formatMemory } from '@/lib/system'

/** GET /api/system tier (config.yaml `tiers`). */
export interface Tier {
  min_gb: number
  max_gb: number | null
  base_model: string
  method: string
  batch_size: number
  grad_accum: number
  max_pixels: number
  grad_checkpointing: boolean
  lr: number
  lora_r: number
  lora_alpha: number
  epochs: number
  warning: string | null
}

export type SystemWithTier = SystemInfo & { tier: Tier }

function tierRange(tier: Tier): string {
  return tier.max_gb === null ? `${tier.min_gb} GB+ tier` : `${tier.min_gb}–${tier.max_gb} GB tier`
}

function methodText(tier: Tier): string {
  const method = { lora: 'LoRA', qlora: 'QLoRA' }[tier.method.toLowerCase()] ?? tier.method
  return tier.grad_checkpointing ? `${method}, grad checkpointing` : method
}

function Kv({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3.5 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="m-0 text-right font-semibold tabular">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

/** Hardware tier from /api/system; on a machine that cannot train, says so and why. */
export function TierCard({ system, models }: { system: SystemWithTier; models: ModelInfo[] }) {
  if (!system.apple_silicon && !system.training.enabled) {
    return (
      <Card data-testid="tier-card">
        <CardContent className="grid gap-2.5">
          <div className="flex items-center justify-between gap-2">
            <CardTitle>Hardware</CardTitle>
            <StatusChip status="failed" label="Training unavailable" />
          </div>
          <Kv
            rows={[
              ['Chip', system.chip],
              ['Memory', formatMemory(system.memory_gb)],
              ['Metal', system.metal ? 'Available' : 'No'],
            ]}
          />
          <p className="m-0 text-sm text-muted-foreground">
            MLX training needs Apple Silicon. OCR with Claude and evaluation still work on this machine.
          </p>
        </CardContent>
      </Card>
    )
  }
  const tier = system.tier
  const base = models.find((m) => m.id === tier.base_model)?.label ?? tier.base_model
  return (
    <Card data-testid="tier-card">
      <CardContent className="grid gap-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle>Hardware tier</CardTitle>
          <StatusChip tone="outline" label={tierRange(tier)} icon={null} />
        </div>
        <Kv
          rows={[
            ['Chip', system.chip],
            ['Unified memory', formatMemory(system.memory_gb)],
            ['Metal', system.metal ? 'Available' : 'No'],
            ['Base model', base],
            ['Method', methodText(tier)],
          ]}
        />
        {tier.warning && <p className="m-0 text-xs text-warning">{tier.warning}</p>}
        <p className="m-0 text-xs text-muted-foreground">
          From GET /api/system. Defaults below come from this tier in config.yaml.
        </p>
      </CardContent>
    </Card>
  )
}
