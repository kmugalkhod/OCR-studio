import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from 'recharts'

import type { MetricPoint } from '@/lib/runs'

const AXIS = { fontSize: 11, fill: 'hsl(var(--muted-foreground))', fontFamily: 'var(--font-sans)' }

function fmt(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(3) : '—'
}

/**
 * DESIGN.md → LossChart: train loss solid 2px in --series-trained, val loss dashed with dots at eval steps in
 * --series-claude, epoch dividers, and a live end dot. The legend writes the latest values in text.
 */
export function LossChart({ points, live = false }: { points: MetricPoint[]; live?: boolean }) {
  const data = points
    .filter((p) => typeof p.step === 'number')
    .map((p) => ({ step: p.step, train: p.train_loss ?? null, val: p.val_loss ?? null, epoch: p.epoch }))
  const lastTrain = [...data].reverse().find((d) => d.train !== null)
  const vals = data.map((d) => d.val).filter((v): v is number => typeof v === 'number')
  const bestVal = vals.length ? Math.min(...vals) : null
  const lastVal = vals.length ? vals[vals.length - 1] : null
  const totalSteps = points.reduce((m, p) => Math.max(m, p.total_steps ?? 0), 0)
  const dividers: number[] = []
  for (let i = 1; i < data.length; i++) {
    const a = data[i - 1].epoch
    const b = data[i].epoch
    if (typeof a === 'number' && typeof b === 'number' && Math.floor(b) > Math.floor(a)) dividers.push(data[i].step)
  }
  const label = data.length
    ? `Loss chart: train loss ${fmt(lastTrain?.train)} at step ${lastTrain?.step ?? 0}${
        lastVal !== null ? `, validation loss ${fmt(lastVal)}` : ''
      }`
    : 'Loss chart: waiting for the first step'

  return (
    <div className="grid gap-2" data-testid="loss-chart">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="m-0 font-sans text-base font-semibold">Loss</h4>
        <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
          <span className="inline-flex items-center gap-[5px]">
            <i className="inline-block size-2 rounded-[2px] bg-series-trained" aria-hidden="true" />
            Train <span className="tabular">{fmt(lastTrain?.train)}</span>
          </span>
          <span className="inline-flex items-center gap-[5px]">
            <i className="inline-block size-2 rounded-[2px] bg-series-claude" aria-hidden="true" />
            Val <span className="tabular">{fmt(lastVal)}</span>
            {lastVal !== null && lastVal === bestVal ? ' (best)' : ''}
          </span>
        </div>
      </div>
      <div role="img" aria-label={label} className="h-[220px] w-full">
        {data.length === 0 ? (
          <div className="grid h-full place-items-center rounded-md border border-dashed border-input text-sm text-muted-foreground">
            {live ? 'Waiting for the first training step' : 'No loss values recorded for this run'}
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 10, right: 10, bottom: 4, left: 0 }}>
              <CartesianGrid vertical={false} stroke="hsl(var(--border))" />
              <XAxis
                dataKey="step"
                type="number"
                domain={[0, totalSteps || 'dataMax']}
                tick={AXIS}
                tickLine={false}
                axisLine={{ stroke: 'hsl(var(--border))' }}
                allowDecimals={false}
              />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} width={40} tickFormatter={(v: number) => v.toFixed(1)} />
              {dividers.map((step) => (
                <ReferenceLine key={step} x={step} stroke="hsl(var(--border))" strokeDasharray="3 3" />
              ))}
              <Line
                type="monotone"
                dataKey="train"
                stroke="hsl(var(--series-trained))"
                strokeWidth={2}
                isAnimationActive={false}
                connectNulls
                dot={(props: { cx?: number; cy?: number; index?: number }) =>
                  live && props.index === data.length - 1 && props.cx !== undefined && props.cy !== undefined ? (
                    <circle
                      key="end"
                      cx={props.cx}
                      cy={props.cy}
                      r={4}
                      fill="hsl(var(--series-trained))"
                      stroke="hsl(var(--card))"
                      strokeWidth={2}
                    />
                  ) : (
                    <g key={props.index} />
                  )
                }
              />
              <Line
                type="linear"
                dataKey="val"
                stroke="hsl(var(--series-claude))"
                strokeWidth={1.75}
                strokeDasharray="4 3"
                isAnimationActive={false}
                connectNulls
                dot={{ r: 3, fill: 'hsl(var(--card))', stroke: 'hsl(var(--series-claude))', strokeWidth: 1.75 }}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  )
}
