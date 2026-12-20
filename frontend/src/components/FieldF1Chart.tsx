import { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { SERIES_VAR, type ModelMetrics } from '@/components/Leaderboard'

type Group = 'field' | 'type'

type FieldF1ChartProps = {
  models: ModelMetrics[]
  /** Rows: schema field paths (group = field) or type names (group = type). */
  rows: string[]
  group: Group
}

/** True at phone width (≤ 700px), where field names are angled so they do not overlap. */
function useNarrow(): boolean {
  const query = '(max-width: 700px)'
  const [narrow, setNarrow] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches)
  useEffect(() => {
    const mql = window.matchMedia(query)
    const onChange = () => setNarrow(mql.matches)
    mql.addEventListener('change', onChange)
    return () => mql.removeEventListener('change', onChange)
  }, [])
  return narrow
}

function scores(m: ModelMetrics, group: Group) {
  return group === 'field' ? m.per_field : m.by_type
}

/** Grouped bars of F1 per field (or per field type), one series per model, 0–1 axis. Always paired with a table. */
export function FieldF1Chart({ models, rows, group }: FieldF1ChartProps) {
  const angled = useNarrow() && rows.length > 3
  const data = rows.map((row) => {
    const entry: Record<string, number | string> = { name: row }
    for (const m of models) entry[m.model] = scores(m, group)[row]?.f1 ?? 0
    return entry
  })
  const summary = rows
    .map((row) => `${row}: ${models.map((m) => `${m.model} ${(scores(m, group)[row]?.f1 ?? 0).toFixed(2)}`).join(', ')}`)
    .join('; ')
  return (
    <div role="img" aria-label={`F1 per ${group === 'field' ? 'field' : 'field type'}. ${summary}`} className={angled ? "h-[284px] w-full" : "h-[250px] w-full"}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 10, right: 6, bottom: 4, left: -6 }} barGap={3} barCategoryGap="22%">
          <CartesianGrid vertical={false} stroke="hsl(var(--border))" />
          <XAxis
            dataKey="name"
            tickLine={false}
            axisLine={false}
            interval={0}
            angle={angled ? -35 : 0}
            textAnchor={angled ? 'end' : 'middle'}
            height={angled ? 64 : 30}
            tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))', fontFamily: 'var(--font-sans)' }}
          />
          <YAxis
            domain={[0, 1]}
            ticks={[0, 0.25, 0.5, 0.75, 1]}
            tickFormatter={(v: number) => v.toFixed(2)}
            tickLine={false}
            axisLine={false}
            width={42}
            tick={{ fontSize: 11, fill: 'hsl(var(--muted-foreground))', fontFamily: 'var(--font-sans)' }}
          />
          <Tooltip
            cursor={{ fill: 'hsl(var(--muted))' }}
            formatter={(v: number, name: string) => [v.toFixed(3), name]}
            contentStyle={{
              background: 'hsl(var(--popover))',
              border: '1px solid hsl(var(--border))',
              borderRadius: 'var(--radius)',
              fontSize: 12,
              color: 'hsl(var(--foreground))',
            }}
          />
          {models.map((m) => (
            <Bar key={m.model} dataKey={m.model} fill={`hsl(var(${SERIES_VAR[m.kind]}))`} radius={[2, 2, 0, 0]} maxBarSize={22} isAnimationActive={false} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
